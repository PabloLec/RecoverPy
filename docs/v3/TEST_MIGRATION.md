# v2 test objectives → v3 tests

Traceability of the 57 v2.3.0 test objectives (reference §25.4). Every v2
test was removed at the R05 cutover (no v2 code is kept, see LEDGER). Each
objective below either has a successor assertion on the real v3 classes or
is dropped on purpose because the v2 behaviour itself was removed or was
defective (*inverted*).

| v2 test (file::function) | Lot | v3 successor / decision |
|---|---|---|
| integration/test_block_extractor_integration (2 tests) | R03/R05 | contract/test_image_source::reads_match_file_bytes_for_odd_sizes; export/test_service (exact binary bytes) |
| integration/test_env_errors::not_root (*inverted*: non-blocking advice) | R05 | ui/test_workflow::environment_advice_is_a_notice_never_a_blocking_modal |
| integration/test_env_errors::invalid_python_version | R02 | unit/test_cli (refusal before any import) |
| integration/test_env_errors::not_linux (*inverted*: 3 OS supported) | R05 | unit/test_bootstrap (advice per platform, no Linux fallback) |
| integration/test_env_errors::multiple_errors | R05 | dropped: advice no longer stacks modals |
| integration/test_full_workflow::full_workflow | R05 | ui/test_workflow::full_workflow_saves_exact_text_and_never_writes_the_source |
| integration/test_search_ui_responsiveness | R05 | application/test_controller (non-blocking API), search/test_engine (bounded queue); UI paging bounded by design |
| unit/test_app_ui (footer, help modal, idempotent help) | R05 | ui/test_workflow::keyboard_help_is_idempotent |
| unit/test_block_extractor (4 tests) | R03/R05 | storage/test_reader, contract/test_image_source |
| unit/test_device_discovery::get_partitions_filtered, ::get_partitions_unfiltered | R06 | platforms/linux/test_device::discovery_reports_kinds_mounts_and_technical_loops (technical loops listed on demand); platforms/linux/test_sysfs::inventory_lists_devices_with_sizes_and_mapper_labels |
| unit/test_device_discovery::get_partitions_permission_error | R06 | contract/test_image_source::a_failing_backend_is_reported_without_hiding_the_others |
| unit/test_device_io::get_device_info_fallback_for_regular_file | R03 | contract/test_image_source::reads_match_file_bytes_for_odd_sizes, ::sparse_image_beyond_4_gib |
| unit/test_device_io::get_device_info_block_device_ioctl_success, ::…_physical_ioctl_fallback | R06 | platforms/linux/test_device::open_reads_through_the_session_and_freezes_geometry, ::optional_capabilities_absent_do_not_fail_the_open |
| unit/test_device_io::get_logical_block_size_permission_error, ::…_ioctl_error (*inverted*: v2 fell back to 512, v3 refuses an unknown geometry) | R06 | platforms/linux/test_device::open_refuses_another_device_or_unusable_geometry, ::unsupported_ioctl_abi_is_refused |
| unit/test_folder_only_directory_tree (2 tests) | R05 | dropped: widget replaced by the path picker (directory mode filters folders) |
| unit/test_params_screen::check_action_disables_start_without_input | R05 | ui/test_workflow (start refused without a valid source) |
| unit/test_partition_list::discovery_error_does_not_crash | R05 | application/test_controller::discovery_is_coalesced_and_off_thread; errors land in the report |
| unit/test_path_edit_screen (3 tests) | R05 | ui/test_workflow (folder chosen through the picker result) |
| unit/test_result_screen (4 tests) | R05 | ui/test_workflow (preview, Add, empty selection, control sequences) |
| unit/test_save_screen::check_action_disables_save_without_saver | R05 | ui/test_workflow::save_is_unavailable_with_an_empty_selection |
| unit/test_saver (6 tests; save_no_path *inverted*: no cwd default) | R05 | export/test_service, export/test_policy, contract/test_destination, application/test_controller (save) |
| unit/test_scanner (4 tests) | R04 | search/test_scanner |
| unit/test_search_engine (9 tests) | R04 | search/test_engine, search/test_result_pipe, application/test_controller |
| unit/test_search_screen (3 tests) | R05 | ui/test_workflow (completion, results, back then new search) |
