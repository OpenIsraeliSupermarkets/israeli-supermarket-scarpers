def is_chain_source(file_name):
    """Whether the name can tell its chain: it is neither NULL nor all-zero."""
    return "null" not in file_name.lower() and "0000000000000" not in file_name


class FilterState:  # pylint: disable=too-many-instance-attributes
    """Track the state of files as they pass through filters"""

    def __init__(self):
        self.total_input = 0
        self.after_already_downloaded = 0
        self.after_store_id = 0
        self.after_file_types = 0
        self.after_date_filter = 0
        self.final_output = 0
        self.files_was_filtered_since_already_download = False
        self.unique_seen = set()
        self.file_pass_limit = 0
        self.should_exit = False

    def count_toward_limit(self, file_name):
        """Count a passing file against the limit, unless NULL or all-zero."""
        if is_chain_source(file_name):
            self.file_pass_limit += 1
