# Architecture transition debt

Exact list of findings of `scripts/qualification/architecture_guard_v3.py`
(reference §32.5–6) accepted on the `v3` branch during the transition lots
R02–R05. `tests/architecture/test_architecture_guard.py` requires the guard
output to be **exactly** this list (line numbers ignored): a new violation
fails, and so does a resolved one that is still listed, so the list can only
shrink. It must be empty at R06, when the guard becomes strict.

Every finding below belongs to the v2 route that is still wired into the UI:

| Area | Removed in |
|---|---|
| `models/*` (Partition, SearchParams, SearchProgress, SearchResult) | R04 (search models) / R05–R06 (Partition) |
| `lib/saver.py` | R05 (export service) |
| `lib/storage/byte_range_reader.py` | R03 (reader) / R05 (last call sites) |
| `lib/search/*` path-based I/O and legacy imports | R04 |
| `ui/*` direct calls to search engine, saver, reader, Linux inventory | R05 (controller cutover) / R06 |
| `platforms/linux/inventory.py` → `models.partition` | R06 |

```text
recoverpy/lib/platforms/linux/inventory.py: forbidden dependency: recoverpy.models.partition
recoverpy/lib/platforms/linux/inventory.py: legacy import: recoverpy.models.partition
recoverpy/lib/platforms/linux/inventory.py: legacy import: recoverpy.models.partition.Partition
recoverpy/lib/saver.py: direct I/O outside adapters: open
recoverpy/lib/saver.py: forbidden dependency: recoverpy.log.logger
recoverpy/lib/saver.py: legacy module remains
recoverpy/lib/saver.py: unclassified module
recoverpy/lib/search/binary_scanner.py: direct I/O outside adapters: os.close
recoverpy/lib/search/binary_scanner.py: direct I/O outside adapters: os.open
recoverpy/lib/search/binary_scanner.py: direct I/O outside adapters: os.pread
recoverpy/lib/search/binary_scanner.py: direct I/O outside adapters: os.read
recoverpy/lib/search/search_engine.py: forbidden dependency: recoverpy.lib.platforms.linux.device
recoverpy/lib/search/search_engine.py: forbidden dependency: recoverpy.lib.storage.byte_range_reader
recoverpy/lib/search/search_engine.py: forbidden dependency: recoverpy.lib.text.text_processing
recoverpy/lib/search/search_engine.py: forbidden dependency: recoverpy.models.search_params
recoverpy/lib/search/search_engine.py: forbidden dependency: recoverpy.models.search_progress
recoverpy/lib/search/search_engine.py: forbidden dependency: recoverpy.models.search_result
recoverpy/lib/search/search_engine.py: legacy import: recoverpy.lib.storage.byte_range_reader
recoverpy/lib/search/search_engine.py: legacy import: recoverpy.lib.storage.byte_range_reader.BlockExtractionError
recoverpy/lib/search/search_engine.py: legacy import: recoverpy.lib.storage.byte_range_reader.read_block
recoverpy/lib/search/search_engine.py: legacy import: recoverpy.models.search_params
recoverpy/lib/search/search_engine.py: legacy import: recoverpy.models.search_params.SearchParams
recoverpy/lib/search/search_engine.py: legacy import: recoverpy.models.search_progress
recoverpy/lib/search/search_engine.py: legacy import: recoverpy.models.search_progress.SearchProgress
recoverpy/lib/search/search_engine.py: legacy import: recoverpy.models.search_result
recoverpy/lib/search/search_engine.py: legacy import: recoverpy.models.search_result.SearchResult
recoverpy/lib/storage/byte_range_reader.py: direct I/O outside adapters: open
recoverpy/lib/storage/byte_range_reader.py: direct I/O outside adapters: os.close
recoverpy/lib/storage/byte_range_reader.py: direct I/O outside adapters: os.open
recoverpy/lib/storage/byte_range_reader.py: direct I/O outside adapters: os.pread
recoverpy/lib/storage/byte_range_reader.py: legacy module remains
recoverpy/models/partition.py: legacy module remains
recoverpy/models/partition.py: unclassified module
recoverpy/models/search_params.py: legacy module remains
recoverpy/models/search_params.py: unclassified module
recoverpy/models/search_progress.py: legacy module remains
recoverpy/models/search_progress.py: unclassified module
recoverpy/models/search_result.py: legacy module remains
recoverpy/models/search_result.py: unclassified module
recoverpy/ui/screens/screen_params.py: forbidden dependency: recoverpy.models.partition
recoverpy/ui/screens/screen_params.py: legacy import: recoverpy.models.partition
recoverpy/ui/screens/screen_params.py: legacy import: recoverpy.models.partition.Partition
recoverpy/ui/screens/screen_result.py: forbidden dependency: recoverpy.lib.saver
recoverpy/ui/screens/screen_result.py: forbidden dependency: recoverpy.lib.storage.byte_range_reader
recoverpy/ui/screens/screen_result.py: legacy import: recoverpy.lib.saver
recoverpy/ui/screens/screen_result.py: legacy import: recoverpy.lib.saver.Saver
recoverpy/ui/screens/screen_result.py: legacy import: recoverpy.lib.storage.byte_range_reader
recoverpy/ui/screens/screen_result.py: legacy import: recoverpy.lib.storage.byte_range_reader.BlockExtractionError
recoverpy/ui/screens/screen_result.py: legacy import: recoverpy.lib.storage.byte_range_reader.read_block
recoverpy/ui/screens/screen_save.py: forbidden dependency: recoverpy.lib.saver
recoverpy/ui/screens/screen_save.py: legacy import: recoverpy.lib.saver
recoverpy/ui/screens/screen_save.py: legacy import: recoverpy.lib.saver.Saver
recoverpy/ui/screens/screen_search.py: forbidden dependency: recoverpy.lib.platforms.linux.device
recoverpy/ui/screens/screen_search.py: forbidden dependency: recoverpy.lib.search.search_engine
recoverpy/ui/screens/screen_search.py: forbidden dependency: recoverpy.models.search_result
recoverpy/ui/screens/screen_search.py: legacy import: recoverpy.models.search_result
recoverpy/ui/screens/screen_search.py: legacy import: recoverpy.models.search_result.SearchResult
recoverpy/ui/widgets/partition_list.py: forbidden dependency: recoverpy.lib.platforms.linux.inventory
recoverpy/ui/widgets/partition_list.py: forbidden dependency: recoverpy.models.partition
recoverpy/ui/widgets/partition_list.py: legacy import: recoverpy.models.partition
recoverpy/ui/widgets/partition_list.py: legacy import: recoverpy.models.partition.Partition
recoverpy/ui/widgets/search_result_list.py: forbidden dependency: recoverpy.models.search_result
recoverpy/ui/widgets/search_result_list.py: legacy import: recoverpy.models.search_result
recoverpy/ui/widgets/search_result_list.py: legacy import: recoverpy.models.search_result.SearchResult
```
