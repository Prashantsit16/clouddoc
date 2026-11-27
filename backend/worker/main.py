import json
import logging
import sys
import os
import time

import boto3
import fitz  # PyMuPDF
from botocore.exceptions import ClientError
from pydantic_settings import BaseSettings, SettingsConfigDict

# Add backend directory to sys.path so we can import app modules
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import SessionLocal
from app.models.document import Document
from app.processing import DocumentPreprocessorPipeline

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

class WorkerSettings(BaseSettings):
    aws_region: str = "us-east-1"
    aws_sqs_queue_name: str = "clouddoc-document-processing"
    processed_storage_dir: str = "storage/processed"
    target_dpi: int = 356
    contrast_threshold: float = 120.0

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore"
    )

settings = WorkerSettings()

# Initialize global pipeline instance
preprocessor_pipeline = DocumentPreprocessorPipeline(
    contrast_threshold=settings.contrast_threshold,
    output_base_dir=settings.processed_storage_dir,
    enable_ocr=True
)

def get_queue_url(sqs_client, queue_name):
    try:
        response = sqs_client.get_queue_url(QueueName=queue_name)
        return response["QueueUrl"]
    except ClientError as e:
        logger.error(f"Failed to get Queue URL for {queue_name}: {e}")
        raise

def extract_text_from_pdf(file_bytes: bytes, document_id: int | str = "doc") -> tuple[str, list]:
    """
    Processes PDF through 356 DPI preprocessor, quality checks (contrast < 120 superposition model),
    saves page images and text files, and returns extracted text.
    """
    try:
        result = preprocessor_pipeline.process_pdf(
            pdf_source=file_bytes,
            document_id=document_id
        )
        logger.info(
            f"Document {document_id} preprocessed: {result.total_pages} pages at 356 DPI. "
            f"Avg Contrast={result.average_contrast}, Enhancements={result.enhancement_count}"
        )
        return result.extracted_text, result.pages
    except Exception as e:
        logger.warning(f"356 DPI preprocessor encountered issue: {e}. Falling back to baseline stream extraction.")
        try:
            text = ""
            with fitz.open(stream=file_bytes, filetype="pdf") as doc:
                for page in doc:
                    text += page.get_text()
            return text.strip(), []
        except Exception as fallback_err:
            logger.error(f"Failed baseline text extraction: {fallback_err}")
            raise ValueError("Invalid or corrupted PDF file") from fallback_err

def upload_page_artifacts(s3_client, bucket_name: str, document: Document, pages: list):
    """Optionally syncs rendered 356 DPI page images and page texts back to S3."""
    if not s3_client or not bucket_name or not pages:
        return
    for page in pages:
        try:
            img_key = f"users/{document.user_id}/documents/{document.id}/pages/page_{page.page_number}.jpg"
            txt_key = f"users/{document.user_id}/documents/{document.id}/pages/page_{page.page_number}.jpg.txt"
            if os.path.exists(page.image_path):
                with open(page.image_path, "rb") as f:
                    s3_client.put_object(Bucket=bucket_name, Key=img_key, Body=f.read(), ContentType="image/jpeg")
            if os.path.exists(page.text_path):
                with open(page.text_path, "rb") as f:
                    s3_client.put_object(Bucket=bucket_name, Key=txt_key, Body=f.read(), ContentType="text/plain")
        except Exception as e:
            logger.warning(f"Could not upload page artifact {page.page_number} to S3: {e}")

def process_message(msg, sqs_client, s3_client, queue_url):
    body = msg.get("Body")
    receipt_handle = msg.get("ReceiptHandle")
    
    if not body:
        logger.warning("Empty message body, skipping.")
        sqs_client.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt_handle)
        return

    try:
        event = json.loads(body)
    except json.JSONDecodeError:
        logger.warning("Message body is not valid JSON, deleting message.")
        sqs_client.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt_handle)
        return

    # Handle test events (like s3:TestEvent)
    if "Event" in event and event["Event"] == "s3:TestEvent":
        logger.info("Received S3 Test Event, deleting.")
        sqs_client.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt_handle)
        return

    records = event.get("Records", [])
    if not records:
        logger.warning("No records found in event, deleting message.")
        sqs_client.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt_handle)
        return

    for record in records:
        event_name = record.get("eventName", "")
        if not event_name.startswith("ObjectCreated:"):
            logger.info(f"Ignoring non-creation event: {event_name}")
            continue

        try:
            s3_data = record["s3"]
            bucket_name = s3_data["bucket"]["name"]
            object_key = s3_data["object"]["key"]
            
            import urllib.parse
            object_key = urllib.parse.unquote_plus(object_key)
            
            logger.info(f"Processing object: {bucket_name}/{object_key}")
        except KeyError as e:
            logger.warning(f"Malformed S3 record missing key {e}, skipping record.")
            continue
            
        process_document(object_key, bucket_name, s3_client)
        
    sqs_client.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt_handle)
    logger.info("Message processed and deleted from SQS.")

def process_document(object_key: str, bucket_name: str, s3_client):
    db = SessionLocal()
    try:
        # 1. Locate Document in DB
        document = db.query(Document).filter(Document.object_key == object_key).first()
        if not document:
            logger.error(f"Document with object_key '{object_key}' not found in database.")
            raise ValueError(f"Document not found for {object_key}")
            
        # 2. Update status to processing
        document.status = "processing"
        db.commit()
        logger.info(f"Document {document.id} status set to processing.")

        # 3. Download object from S3
        try:
            logger.info(f"Worker downloading: s3://{bucket_name}/{object_key}")
            s3_response = s3_client.get_object(Bucket=bucket_name, Key=object_key)
            file_bytes = s3_response["Body"].read()
        except ClientError as e:
            logger.error(f"Failed to download from S3: {e}")
            raise

        # 4. Extract Text with 356 DPI Preprocessing & Quality Checks
        extracted_text, page_results = extract_text_from_pdf(file_bytes, document_id=document.id)
        
        # 5. Persist page artifacts back to S3 if configured
        if s3_client and page_results:
            upload_page_artifacts(s3_client, bucket_name, document, page_results)

        # 6. Save and complete
        document.extracted_text = extracted_text
        document.status = "completed"
        document.error_message = None
        db.commit()
        logger.info(f"Document {document.id} processed successfully with 356 DPI pipeline.")

    except Exception as e:
        logger.error(f"Error processing document {object_key}: {e}")
        try:
            db.rollback()
            doc = db.query(Document).filter(Document.object_key == object_key).first()
            if doc:
                doc.status = "failed"
                doc.error_message = str(e)
                db.commit()
                logger.info(f"Document {doc.id} marked as failed in database.")
        except Exception as db_err:
            logger.error(f"Failed to update database error state: {db_err}")
            
        raise
    finally:
        db.close()

def run_worker():
    sqs = boto3.client("sqs", region_name=settings.aws_region)
    s3 = boto3.client("s3", region_name=settings.aws_region)
    
    queue_url = get_queue_url(sqs, settings.aws_sqs_queue_name)
    logger.info(f"Starting worker with 356 DPI preprocessing. Polling SQS queue: {queue_url}")
    
    while True:
        try:
            response = sqs.receive_message(
                QueueUrl=queue_url,
                MaxNumberOfMessages=1,
                WaitTimeSeconds=20,
                VisibilityTimeout=60
            )
            
            messages = response.get("Messages", [])
            for msg in messages:
                process_message(msg, sqs, s3, queue_url)
                
        except KeyboardInterrupt:
            logger.info("Worker stopped by user.")
            break
        except Exception as e:
            logger.error(f"Unexpected error in polling loop: {e}")
            time.sleep(5)

if __name__ == "__main__":
    run_worker()
