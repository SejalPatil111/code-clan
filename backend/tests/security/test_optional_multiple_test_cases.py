"""Tests for optional multiple input/output test cases across Question Bank, Timed Coding Tests,
Assignments, Academic Practicals, Problem Editing, Privacy, and Independent Grading.
"""

from __future__ import annotations

from dataclasses import dataclass
import subprocess
import sys

from app.grading.comparison import STATUS_ACCEPTED, STATUS_WRONG_ANSWER
from app.grading.evaluators import evaluate_exact
from app.grading.worker import evaluate_submission_by_id
from .conftest import auth


@dataclass
class _StubCompileResult:
    ok: bool = True
    status: str = "Compiled"
    artifact_b64: str = ""
    error_message: str | None = None


@dataclass
class _StubRunResult:
    passed: bool
    status: str
    actual_output: str
    execution_time_ms: float = 5.0
    error_message: str | None = None


class _InProcessPythonExecutor:
    """Deterministic stub SandboxExecutor that executes Python snippets independently per test case
    (no Docker needed in offline unit tests) and records every independent invocation."""

    def __init__(self) -> None:
        self.invocations: list[tuple[str, str]] = []

    def compile_source(self, language: str, code: str) -> _StubCompileResult:
        return _StubCompileResult(ok=True)

    def run_single_test(
        self,
        *,
        language: str,
        code: str,
        artifact_b64: str,
        test_input: str,
        expected_output: str,
    ) -> _StubRunResult:
        self.invocations.append((test_input, expected_output))
        proc = subprocess.run(
            [sys.executable, "-c", code],
            input=test_input,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode != 0:
            return _StubRunResult(
                passed=False,
                status="Runtime Error",
                actual_output=proc.stdout,
                error_message=proc.stderr or f"exit {proc.returncode}",
            )
        matched = evaluate_exact(proc.stdout, expected_output).passed
        return _StubRunResult(
            passed=matched,
            status=STATUS_ACCEPTED if matched else STATUS_WRONG_ANSWER,
            actual_output=proc.stdout,
            error_message=None if matched else "Output did not match expected output.",
        )


def test_create_problem_existing_fields_only_and_backward_compatibility(client, world):
    t_hdr = auth(world["ids"]["teacher"])
    s_hdr = auth(world["ids"]["alice"])

    # 1. Existing fields only (no optional additional pairs, no hidden pair)
    r1 = client.post(
        "/problems",
        headers=t_hdr,
        json={
            "title": "Echo Only Sample",
            "description": "Print the input",
            "difficulty": "Easy",
            "topic": "Basics",
            "test_cases": [{"input": "hello", "expected_output": "hello", "is_hidden": False}],
        },
    )
    assert r1.status_code == 201, r1.text
    p1 = r1.json()
    assert len(p1["test_cases"]) == 1
    assert p1["hidden_test_count"] == 0

    # 2. Existing fields (public + hidden, no additional pairs)
    r2 = client.post(
        "/problems",
        headers=t_hdr,
        json={
            "title": "Legacy Public Plus Hidden",
            "description": "Double a number",
            "difficulty": "Easy",
            "topic": "Math",
            "test_cases": [
                {"input": "5", "expected_output": "10", "is_hidden": False},
                {"input": "21", "expected_output": "42", "is_hidden": True},
            ],
        },
    )
    assert r2.status_code == 201, r2.text
    p2 = r2.json()
    assert len(p2["test_cases"]) == 1
    assert p2["hidden_test_count"] == 1

    # 3. Pre-existing problem created before this change still works for students
    r_old = client.get(f"/problems/{world['practice_id']}", headers=s_hdr)
    assert r_old.status_code == 200
    old_data = r_old.json()
    assert len(old_data["test_cases"]) == 1
    assert old_data["hidden_test_count"] == 1
    assert "HIDDEN-IN" not in r_old.text
    assert "HIDDEN-OUT" not in r_old.text


def test_create_problem_with_multiple_additional_public_and_hidden_pairs_and_grading(client, world):
    t_hdr = auth(world["ids"]["teacher"])
    s_hdr = auth(world["ids"]["alice"])

    # Create problem with mandatory public sample + primary hidden + 3 additional mixed public/hidden pairs
    resp = client.post(
        "/problems",
        headers=t_hdr,
        json={
            "title": "Maximum Element",
            "description": "Read N and N integers, print Maximum: <max>",
            "difficulty": "Easy",
            "topic": "Arrays",
            "test_cases": [
                {"input": "3\n1 5 2", "expected_output": "Maximum: 5", "is_hidden": False},
                {"input": "2\n99 101", "expected_output": "Maximum: 101", "is_hidden": True},
            ],
            "additional_test_cases": [
                {"input": "4\n10 20 30 40", "expected_output": "Maximum: 40", "is_hidden": False},
                {"input": "3\n-5 -10 -2", "expected_output": "Maximum: -2", "is_hidden": True},
                {"input": "5\n100 200 300 400 500", "expected_output": "Maximum: 500", "is_hidden": False},
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    prob = resp.json()
    pid = prob["id"]

    # Student problem endpoint exposes ONLY the 3 public test cases and hides the 2 hidden ones
    stu_prob = client.get(f"/problems/{pid}", headers=s_hdr)
    assert stu_prob.status_code == 200
    sp_data = stu_prob.json()
    assert len(sp_data["test_cases"]) == 3
    assert sp_data["hidden_test_count"] == 2
    assert "99 101" not in stu_prob.text
    assert "-5 -10 -2" not in stu_prob.text
    assert "Maximum: -2" not in stu_prob.text

    # Teacher endpoint returns all 5 test cases
    tch_tcs = client.get(f"/problems/{pid}/test-cases", headers=t_hdr)
    assert tch_tcs.status_code == 200
    assert len(tch_tcs.json()) == 5

    # Student submits CORRECT code
    correct_code = (
        "import sys\n"
        "data = sys.stdin.read().split()\n"
        "n = int(data[0])\n"
        "nums = list(map(int, data[1:1+n]))\n"
        "print(f'Maximum: {max(nums)}')\n"
    )
    sub_ok = client.post(
        "/submissions",
        headers=s_hdr,
        json={"problem_id": pid, "language": "python", "code": correct_code, "submission_type": "practice"},
    )
    assert sub_ok.status_code == 201, sub_ok.text
    sub_ok_id = sub_ok.json()["id"]

    executor = _InProcessPythonExecutor()
    evaluated = evaluate_submission_by_id(sub_ok_id, executor=executor)
    assert evaluated is not None
    assert evaluated.status == STATUS_ACCEPTED
    assert evaluated.passed_count == 5
    assert evaluated.total_count == 5
    assert evaluated.score == 10.0
    # Verify each of the 5 test cases ran independently (not concatenated)
    assert len(executor.invocations) == 5
    assert executor.invocations[0][0] == "3\n1 5 2"
    assert executor.invocations[3][0] == "3\n-5 -10 -2"

    # Student submission detail response must NOT leak hidden test case inputs or expected outputs
    stu_sub_detail = client.get(f"/submissions/{sub_ok_id}", headers=s_hdr)
    assert stu_sub_detail.status_code == 200
    sd = stu_sub_detail.json()
    assert len(sd["public_results"]) == 3
    assert sd["hidden_summary"] == {"total": 2, "passed": 2, "failed": 0}
    assert sd["teacher_hidden_results"] is None
    assert "-5 -10 -2" not in stu_sub_detail.text
    assert "Maximum: -2" not in stu_sub_detail.text
    assert "99 101" not in stu_sub_detail.text

    # Teacher submission detail response DOES see hidden results
    tch_sub_detail = client.get(f"/submissions/{sub_ok_id}", headers=t_hdr)
    assert tch_sub_detail.status_code == 200
    assert len(tch_sub_detail.json()["teacher_hidden_results"]) == 2

    # Student submits BUGGY code (fails on negative numbers because it initializes best = 0)
    buggy_code = (
        "import sys\n"
        "data = sys.stdin.read().split()\n"
        "n = int(data[0])\n"
        "nums = list(map(int, data[1:1+n]))\n"
        "best = 0\n"
        "for x in nums:\n"
        "    if x > best: best = x\n"
        "print(f'Maximum: {best}')\n"
    )
    sub_bad = client.post(
        "/submissions",
        headers=s_hdr,
        json={"problem_id": pid, "language": "python", "code": buggy_code, "submission_type": "practice"},
    )
    assert sub_bad.status_code == 201
    sub_bad_id = sub_bad.json()["id"]

    executor2 = _InProcessPythonExecutor()
    ev_bad = evaluate_submission_by_id(sub_bad_id, executor=executor2)
    assert ev_bad.status == STATUS_WRONG_ANSWER
    assert ev_bad.passed_count == 4
    assert ev_bad.total_count == 5
    assert ev_bad.score == 8.0

    # Student sees 3/3 public passed and 1/2 hidden passed (1 failed), with zero hidden text leaked
    stu_bad = client.get(f"/submissions/{sub_bad_id}", headers=s_hdr)
    assert stu_bad.status_code == 200
    sb = stu_bad.json()
    assert sb["hidden_summary"] == {"total": 2, "passed": 1, "failed": 1}
    assert "-5 -10 -2" not in stu_bad.text
    assert "Maximum: -2" not in stu_bad.text


def test_validation_rejects_incomplete_or_excessive_additional_test_cases(client, world):
    t_hdr = auth(world["ids"]["teacher"])

    # Missing expected output in additional pair -> 422
    r_missing_out = client.post(
        "/problems",
        headers=t_hdr,
        json={
            "title": "Bad Extra TC",
            "description": "Test validation",
            "difficulty": "Easy",
            "topic": "Validation",
            "test_cases": [{"input": "1", "expected_output": "1", "is_hidden": False}],
            "additional_test_cases": [{"input": "2", "expected_output": "   ", "is_hidden": False}],
        },
    )
    assert r_missing_out.status_code == 422

    # Missing input in additional pair -> 422
    r_missing_in = client.post(
        "/problems",
        headers=t_hdr,
        json={
            "title": "Bad Extra TC 2",
            "description": "Test validation",
            "difficulty": "Easy",
            "topic": "Validation",
            "test_cases": [{"input": "1", "expected_output": "1", "is_hidden": False}],
            "additional_test_cases": [{"input": "", "expected_output": "2", "is_hidden": True}],
        },
    )
    assert r_missing_in.status_code == 422

    # Excessive additional test cases (>30) -> 422
    too_many = [{"input": str(i), "expected_output": str(i), "is_hidden": False} for i in range(31)]
    r_too_many = client.post(
        "/problems",
        headers=t_hdr,
        json={
            "title": "Too Many Extra",
            "description": "Test cap",
            "difficulty": "Easy",
            "topic": "Validation",
            "test_cases": [{"input": "0", "expected_output": "0", "is_hidden": False}],
            "additional_test_cases": too_many,
        },
    )
    assert r_too_many.status_code == 422


def test_edit_problem_test_cases_preserves_submission_history(client, world):
    t_hdr = auth(world["ids"]["teacher"])
    s_hdr = auth(world["ids"]["alice"])

    # Create problem with 3 test cases
    r = client.post(
        "/problems",
        headers=t_hdr,
        json={
            "title": "Editable Problem",
            "description": "Print x + 1",
            "difficulty": "Easy",
            "topic": "Math",
            "test_cases": [{"input": "1", "expected_output": "2", "is_hidden": False}],
            "additional_test_cases": [
                {"input": "10", "expected_output": "11", "is_hidden": False},
                {"input": "99", "expected_output": "100", "is_hidden": True},
            ],
        },
    )
    assert r.status_code == 201
    pid = r.json()["id"]
    tcs = client.get(f"/problems/{pid}/test-cases", headers=t_hdr).json()
    assert len(tcs) == 3

    # Submit and grade once so SubmissionResult rows reference all 3 test_case IDs
    code = "print(int(input()) + 1)"
    sub = client.post(
        "/submissions",
        headers=s_hdr,
        json={"problem_id": pid, "language": "python", "code": code, "submission_type": "practice"},
    ).json()
    ev = evaluate_submission_by_id(sub["id"], executor=_InProcessPythonExecutor())
    assert ev.status == STATUS_ACCEPTED
    assert ev.total_count == 3

    # Teacher edits problem: keeps TC 0, removes TC 1 (has SubmissionResult -> must soft-archive!),
    # modifies TC 2, and adds a brand-new TC 3
    upd = client.put(
        f"/problems/{pid}",
        headers=t_hdr,
        json={
            "title": "Editable Problem v2",
            "test_cases": [
                {"id": tcs[0]["id"], "input": "1", "expected_output": "2", "is_hidden": False},
                {"id": tcs[2]["id"], "input": "50", "expected_output": "51", "is_hidden": True},
                {"input": "7", "expected_output": "8", "is_hidden": False},
            ],
        },
    )
    assert upd.status_code == 200, upd.text
    upd_data = upd.json()
    assert len(upd_data["test_cases"]) == 2
    assert upd_data["hidden_test_count"] == 1

    # Teacher active list has 3 test cases (removed one is soft-archived)
    tcs_after = client.get(f"/problems/{pid}/test-cases", headers=t_hdr).json()
    assert len(tcs_after) == 3
    assert all(tc["id"] != tcs[1]["id"] for tc in tcs_after)

    # Historical submission #1 still loads cleanly with its original 3 results intact
    old_sub = client.get(f"/submissions/{sub['id']}", headers=s_hdr)
    assert old_sub.status_code == 200
    assert old_sub.json()["total_count"] == 3

    # New submission grades against the updated 3 active test cases only
    sub2 = client.post(
        "/submissions",
        headers=s_hdr,
        json={"problem_id": pid, "language": "python", "code": code, "submission_type": "practice"},
    ).json()
    exec2 = _InProcessPythonExecutor()
    ev2 = evaluate_submission_by_id(sub2["id"], executor=exec2)
    assert ev2.status == STATUS_ACCEPTED
    assert ev2.passed_count == 3
    assert ev2.total_count == 3
    assert [inp for inp, _ in exec2.invocations] == ["1", "50", "7"]


def test_timed_coding_test_assignment_and_practical_reuse_additional_test_cases(client, world):
    t_hdr = auth(world["ids"]["teacher"])
    s_hdr = auth(world["ids"]["alice"])
    alice_id = world["ids"]["alice"]

    # 1. Timed Coding Test with custom question having additional public + hidden test cases
    ct_resp = client.post(
        "/coding-tests",
        headers=t_hdr,
        json={
            "title": "Midterm Multi-Case Test",
            "description": "Timed exam",
            "duration": 60,
            "problem_ids": [],
            "custom_problems": [
                {
                    "title": "Square Number",
                    "description": "Output n*n",
                    "difficulty": "Easy",
                    "topic": "Math",
                    "sample_input": "3",
                    "sample_output": "9",
                    "hidden_input": "12",
                    "hidden_output": "144",
                    "additional_test_cases": [
                        {"input": "5", "expected_output": "25", "is_hidden": False},
                        {"input": "-4", "expected_output": "16", "is_hidden": True},
                    ],
                }
            ],
        },
    )
    assert ct_resp.status_code == 201, ct_resp.text
    ct = ct_resp.json()
    ct_id = ct["id"]
    ct_prob_id = ct["problems"][0]["problem_id"]

    # Verify all 4 test cases were created (2 public, 2 hidden)
    ct_tcs = client.get(f"/problems/{ct_prob_id}/test-cases", headers=t_hdr).json()
    assert len(ct_tcs) == 4
    assert sum(1 for tc in ct_tcs if not tc["is_hidden"]) == 2
    assert sum(1 for tc in ct_tcs if tc["is_hidden"]) == 2

    # 2. Assign the same problem to an Assignment and an Academic Practical
    asgn_resp = client.post(
        "/assignments",
        headers=t_hdr,
        json={
            "title": "Multi-Case Assignment",
            "problem_ids": [ct_prob_id],
            "student_ids": [alice_id],
        },
    )
    assert asgn_resp.status_code == 201, asgn_resp.text
    asgn_id = asgn_resp.json()["id"]

    prac_resp = client.post(
        "/practicals",
        headers=t_hdr,
        json={
            "practical_number": 1,
            "title": "Multi-Case Practical",
            "subject_name": "Data Structures",
            "problem_id": ct_prob_id,
            "max_marks": 20.0,
            "student_ids": [alice_id],
        },
    )
    assert prac_resp.status_code == 201, prac_resp.text
    prac_id = prac_resp.json()["id"]

    # 3. Grade submissions across Coding Test, Assignment, and Academic Practical
    code = "n = int(input())\nprint(n * n)"

    for sub_payload, expected_max in [
        ({"problem_id": ct_prob_id, "language": "python", "code": code, "submission_type": "coding_test", "coding_test_id": ct_id}, 10.0),
        ({"problem_id": ct_prob_id, "language": "python", "code": code, "submission_type": "assignment", "assignment_id": asgn_id}, 10.0),
        ({"problem_id": ct_prob_id, "language": "python", "code": code, "submission_type": "practical", "practical_id": prac_id}, 20.0),
    ]:
        sub_r = client.post("/submissions", headers=s_hdr, json=sub_payload)
        assert sub_r.status_code == 201, sub_r.text
        ev = evaluate_submission_by_id(sub_r.json()["id"], executor=_InProcessPythonExecutor())
        assert ev.status == STATUS_ACCEPTED
        assert ev.passed_count == 4
        assert ev.total_count == 4
        assert ev.score == expected_max
