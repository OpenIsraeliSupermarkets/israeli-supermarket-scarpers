from il_supermarket_scarper.engines import Cerberus
from il_supermarket_scarper.utils import DumpFolderNames


class Yellow(Cerberus):
    """scraper for yellow"""

    def __init__(self, file_output=None, status_database=None):
        super().__init__(
            chain=DumpFolderNames.YELLOW,
            chain_id="7290644700005",
            file_output=file_output,
            status_database=status_database,
            ftp_username="Paz",
            ftp_password="lfpQ5@b",
            max_threads=10,
        )
