from celery import Celery

from app.core.config import get_settings

s = get_settings()
celery_app = Celery("docintel", broker=s.redis_url, backend=s.redis_url, include=["app.worker.tasks"])
celery_app.conf.update(
    task_acks_late=True,                 # a crashed worker's task goes back to the queue
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,        # long OCR tasks: don't hoard work on one worker
    task_track_started=True,
    task_time_limit=60 * 60,
    task_soft_time_limit=55 * 60,
    result_expires=24 * 3600,
    task_always_eager=s.celery_eager,
    task_eager_propagates=False,
    task_routes={"app.worker.tasks.read_page_batch": {"queue": "ocr"}},
    task_default_queue="default",
)
