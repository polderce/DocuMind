from celery import Celery

from app.core.config import get_settings

PROCESS_DOCUMENT = "documind.process_document"

celery_app = Celery("documind", broker=get_settings().redis_broker_url())
celery_app.conf.update(
    accept_content=["json"],
    task_default_queue="documind.documents",
    task_ignore_result=True,
    task_acks_late=True,
    task_publish_retry=False,
    broker_connection_retry_on_startup=True,
    broker_transport_options={
        "socket_connect_timeout": 3,
        "socket_timeout": 3,
        "visibility_timeout": 300,
    },
    worker_concurrency=1,
    worker_prefetch_multiplier=1,
    worker_enable_remote_control=False,
)
