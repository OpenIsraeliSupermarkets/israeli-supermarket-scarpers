import os

from il_supermarket_scarper.utils.files.file_output import (
    DiskFileOutput,
    InMemoryQueueHandler,
    QueueFileOutput,
)
from il_supermarket_scarper.utils.scraping.folders_name import DumpFolderNames

from .base import AbstractDataBase
from .json_file import JsonDataBase, SCRAPER_BATCH_SIZE
from .mongo import MongoDataBase


def create_status_database_for_scraper(scraper_name, config):
    """Create a status database instance for a specific scraper based on config.

    Args:
        scraper_name: Name of the scraper (e.g., "BAREKET")
        config: Configuration dictionary with database_type and other settings

    Returns:
        JsonDataBase or MongoDataBase instance
    """
    target_folder = DumpFolderNames[scraper_name].value
    database_name = target_folder

    # Use default config if None
    if config is None:
        config = {
            "database_type": "json",
            "base_path": "dumps/status",
        }

    database_type = config.get("database_type", "json")

    if database_type == "json":
        # JSON file database
        base_path = config.get("base_path", "dumps/status")
        return JsonDataBase(
            database_name, base_path=base_path, batch_size=SCRAPER_BATCH_SIZE
        )

    if database_type == "mongo":
        # MongoDB database
        connection_url = config.get("connection_url", "localhost")
        collection_name = config.get("collection_name", "scraper_status")
        db = MongoDataBase(database_name, connection_url, collection_name)
        return db

    raise ValueError(
        f"Unknown database_type: {database_type}. Must be 'json' or 'mongo'"
    )


def _memory_queue_maxsize(config):
    """Return the in-memory queue bound. ``0`` means unbounded."""
    raw = config.get("max_queue_size", 0)
    if raw is None or raw == "":
        raw = 0
    try:
        maxsize = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"max_queue_size must be an integer, but got {raw}"
        ) from exc
    if isinstance(raw, bool) or maxsize < 0:
        raise ValueError(f"max_queue_size must be an integer >= 0, but got {raw}")
    return maxsize


def create_file_output_for_scraper(scraper_name, config):
    """
    Create a file_output instance for a specific scraper based on config.

    Args:
        scraper_name: Name of the scraper
        config: Configuration dictionary
    """
    target_folder = DumpFolderNames[scraper_name].value

    # Use default config if None
    if config is None:
        config = {
            "output_mode": "disk",
            "base_storage_path": "dumps",
        }

    if config.get("output_mode") == "disk":
        # Disk output mode
        base_path = config.get("base_storage_path", "dumps")
        return DiskFileOutput(storage_path=os.path.join(base_path, target_folder))

    if config.get("output_mode") == "queue":
        # Queue output mode
        queue_type = config.get("queue_type", "memory")

        if queue_type == "memory":
            return QueueFileOutput(
                InMemoryQueueHandler(
                    queue_name=target_folder,
                    maxsize=_memory_queue_maxsize(config),
                )
            )
    return None
