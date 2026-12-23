import logging

from celery import shared_task

from chatbot.utils.tracing.langfuse_client import stage_trace, update_trace_output

logger = logging.getLogger('django')


@shared_task(bind=True)
def classify_media_themes(self, media_id, use_file_text=False, fill_missing_metadata=False):
    from chatbot.models import Media
    from chatbot.utils.themes.theme_classification_service import MediaThemeClassificationService

    media = Media.objects.select_related('company_bot__company').filter(id=media_id).first()
    if not media:
        logger.warning(f"[ThemeClassifier] media_id={media_id} not found; skipping")
        return None

    with stage_trace(
        'theme_classification',
        session_id=self.request.id,
        metadata={
            'media_id': media_id,
            'use_file_text': use_file_text,
            'fill_missing_metadata': fill_missing_metadata,
        },
        input={'media_id': media_id, 'media_name': media.name},
    ):
        try:
            outcome = MediaThemeClassificationService(
                media, use_file_text=use_file_text, fill_missing_metadata=fill_missing_metadata
            ).run().as_dict()
            update_trace_output(outcome)
            return outcome
        except Exception as e:
            logger.exception(f"[ThemeClassifier] media_id={media_id} classification failed: {e}")
            raise
