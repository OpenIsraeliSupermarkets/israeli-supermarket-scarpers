def is_chain_file(file_name, chain_ids):
    """Whether the file is named with one of the chain's IDs."""
    return any(chain_id in file_name for chain_id in chain_ids)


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

    def count_toward_limit(self, file_name, chain_ids):
        """Count a passing file against the limit if it is one of this chain.

        Files carrying another chain ID, or the all-zero one, pass uncounted.
        """
        if is_chain_file(file_name, chain_ids):
            self.file_pass_limit += 1
