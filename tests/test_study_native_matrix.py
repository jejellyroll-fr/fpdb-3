from tools.study_native_matrix import junit_counts


def test_junit_counts_includes_skips_and_failures(tmp_path):
    report = tmp_path / "junit.xml"
    report.write_text(
        "<testsuites><testsuite><testcase/><testcase><skipped/></testcase>"
        "<testcase><failure/></testcase><testcase><error/></testcase></testsuite></testsuites>",
        encoding="utf-8",
    )
    assert junit_counts(report) == {"tests": 4, "skipped": 1, "failures": 1, "errors": 1}
