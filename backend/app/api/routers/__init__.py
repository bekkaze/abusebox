from app.api.routers.auth import router as auth_router
from app.api.routers.blacklist import router as blacklist_router
from app.api.routers.dmarc import router as dmarc_router
from app.api.routers.events import router as events_router
from app.api.routers.hostname import router as hostname_router
from app.api.routers.outcomes import router as outcomes_router
from app.api.routers.settings import router as settings_router
from app.api.routers.tools import router as tools_router

__all__ = [
    "auth_router", "blacklist_router", "dmarc_router", "events_router", "hostname_router", "outcomes_router",
    "settings_router", "tools_router",
]
