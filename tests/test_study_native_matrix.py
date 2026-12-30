from tools.study_native_matrix import coverage_complete, junit_counts, junit_coverage, required_cases


def test_junit_counts_includes_skips_and_failures(tmp_path):
    report = tmp_path / "junit.xml"
    report.write_text(
        "<testsuites><testsuite><testcase/><testcase><skipped/></testcase>"
        "<testcase><failure/></testcase><testcase><error/></testcase></testsuite></testsuites>",
        encoding="utf-8",
    )
    assert junit_counts(report) == {"tests": 4, "skipped": 1, "failures": 1, "errors": 1}


def test_native_geometry_skips_leave_coverage_incomplete(tmp_path):
    report = tmp_path / "junit.xml"
    report.write_text(
        '<testsuite><testcase classname="tests.qt.test_study_assembled_acceptance" name="large">'
        '<skipped message="Skipped: Window manager allocated 1280x720 for 1920x1080"/>'
        '</testcase><testcase classname="tests.qt.test_study_states_acceptance_1731" name="state"/>'
        '</testsuite>',
        encoding="utf-8",
    )
    cases = junit_coverage(report)
    assert cases[0] == {
        "suite": "test_study_assembled_acceptance", "case": "large", "status": "skipped",
        "reason": "window_manager_geometry", "allocated": "1280x720", "requested": "1920x1080",
    }
    assert not coverage_complete(cases)
    complete = [{"suite": suite, "case": case, "status": "passed"} for suite, case in required_cases()]
    assert coverage_complete(complete)
    assert not coverage_complete(complete[1:])
    complete[0]["status"] = "skipped"
    assert not coverage_complete(complete)


def test_other_skip_messages_are_not_copied_to_evidence(tmp_path):
    report = tmp_path / "junit.xml"
    report.write_text(
        '<testsuite><testcase classname="test" name="case"><skipped message="private path"/></testcase></testsuite>',
        encoding="utf-8",
    )
    assert junit_coverage(report)[0]["reason"] == "other_skip"
    assert "private" not in str(junit_coverage(report))
