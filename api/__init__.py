from .status import router as status_router
from .sentry import router as sentry_router
from .premium import router as premium_router
from .config import router as config_router
from .modules import router as modules_router
from .embeds import router as embeds_router
from .forums import router as forums_router
from .moderation import router as moderation_router
from .safety import router as safety_router
from .logging import router as logging_router
from .settings import router as settings_router
from .roles import router as roles_router
from .automation import router as automation_router
from .tickets import router as tickets_router
from .engagement import router as engagement_router

__all__ = ["status_router", "sentry_router", "premium_router", "config_router", "modules_router",
           "embeds_router", "forums_router", "moderation_router", "safety_router",
           "logging_router", "settings_router", "roles_router", "automation_router", "tickets_router",
           "engagement_router"]
