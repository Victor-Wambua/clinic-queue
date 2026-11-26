from django.conf import settings

from .domain import QueueRules


def get_rules() -> QueueRules:
    return QueueRules(
        starvation_minutes=settings.QUEUE_STARVATION_MINUTES,
        skip_grace_minutes=settings.QUEUE_SKIP_GRACE_MINUTES,
        notify_position=settings.QUEUE_NOTIFY_POSITION,
        late_grace_minutes=settings.APPOINTMENT_LATE_GRACE_MINUTES,
        appointment_no_show_minutes=settings.APPOINTMENT_NO_SHOW_MINUTES,
        estimator_window_size=settings.ESTIMATOR_WINDOW_SIZE,
        estimator_window_days=settings.ESTIMATOR_WINDOW_DAYS,
        estimator_min_samples=settings.ESTIMATOR_MIN_SAMPLES,
    )
