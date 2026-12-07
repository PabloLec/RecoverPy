# v2 test objectives → v3 tests

Traceability of the 57 v2.3.0 test objectives (reference §25.4). Each v2 test
keeps characterising v2 behaviour until its lot replaces it with a test on the
real v3 classes. A replaced objective is never deleted without a successor
assertion. Defective v2 behaviour is inverted on purpose (marked *inverted*).

Status: `v2` = still the v2 test, `v3` = replaced (new node IDs listed).

| v2 test (file::function) | Lot | Status | v3 test(s) |
|---|---|---|---|
| integration/test_block_extractor_integration::extract_range_from_fake_disk_image | R05 | v2 | |
| integration/test_block_extractor_integration::read_range_exact_bytes_from_fake_disk_image | R03 | v3 (v2 kept until R05) | contract/test_image_source::reads_match_file_bytes_for_odd_sizes |
| integration/test_env_errors::not_root (*inverted*: non-blocking advice) | R05 | v2 | |
| integration/test_env_errors::invalid_python_version (CLI refusal, no modal) | R02 | v2 | |
| integration/test_env_errors::not_linux (*inverted*: 3 OS supported) | R05 | v2 | |
| integration/test_env_errors::multiple_errors | R05 | v2 | |
| integration/test_full_workflow::full_workflow | R05 | v2 | |
| integration/test_search_ui_responsiveness::ui_remains_responsive_during_scan | R05 | v2 | |
| unit/test_app_ui (3 tests: footer, help modal, idempotent help) | R05 | v2 | |
| unit/test_block_extractor (4 tests) | R03/R05 | v2 | |
| unit/test_device_discovery (3 tests) | R06 | v2 | |
| unit/test_device_io (5 tests) | R03/R06 | partly v3 | fallback_for_regular_file → contract/test_image_source (size, alignment 1, B=512); ioctl cases → R06 |
| unit/test_folder_only_directory_tree (2 tests) | R05 | v2 | |
| unit/test_params_screen::check_action_disables_start_without_input | R05 | v2 | |
| unit/test_partition_list::partition_list_discovery_error_does_not_crash | R05/R06 | v2 | |
| unit/test_path_edit_screen (3 tests) | R05 | v2 | |
| unit/test_result_screen (4 tests) | R05 | v2 | |
| unit/test_save_screen::check_action_disables_save_without_saver | R05 | v2 | |
| unit/test_saver (6 tests; save_no_path *inverted*: no cwd default) | R05 | v2 | |
| unit/test_scanner (4 tests) | R04 | v3 (v2 kept until R05) | unit/search/test_scanner (oracle, tail, empty, boundaries, short window, checkpoint) |
| unit/test_search_engine (9 tests) | R04 | v3 (v2 kept until R05) | unit/search/test_engine, test_result_pipe, application/test_controller (query, progress only at COMPLETED, bounded queue, stop/pause) |
| unit/test_search_screen (3 tests) | R05 | v2 | |

## R01 changes (suite independence, V8-A14)

- `tests/conftest.py`: the autouse boundary mocks and the `search_engine`
  fixture are now function-scoped; every `session_mocker` became `mocker`, so
  no patch survives its test.
- `unit/test_search_engine`: `progress_after_search`, `list_items_queue_size`
  and `list_items_queue_content` each run their own search to completion; the
  content test asserts cardinality before comparing the full list (the v2 loop
  passed vacuously on an empty queue).
- `integration/helper`: the module-level `EXPECTED_SAVE_RESULT` became a
  per-test dict.
- `unit/test_saver::save_no_path`: `monkeypatch.chdir` restores the cwd.
- `scripts/qualification/check_test_isolation.py`: runs every test alone, then
  the suite reversed and shuffled. Result on `v3`: 57/57 isolated, reversed and
  shuffled runs pass.
