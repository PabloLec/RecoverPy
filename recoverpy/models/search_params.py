"""Search request parameters derived from user input (no I/O)."""


class SearchParams:
    def __init__(self, partition: str, search_string: str, block_size: int):
        if block_size <= 0:
            raise ValueError("block_size must be > 0")
        self.search_string = search_string
        self.partition = partition
        self.block_size = block_size
        self.searched_lines = search_string.strip().splitlines()
        self.is_multi_line = len(self.searched_lines) > 1
