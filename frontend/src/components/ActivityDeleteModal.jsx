import { useEffect, useState } from "react";
import { AlertTriangle, Archive, Download, Trash2 } from "lucide-react";
import {
  deleteAssignment,
  deleteCodingTest,
  deletePractical,
  deleteProblem,
  fetchContentImpact,
} from "../api";
import ExportReportsModal from "./ExportReportsModal";
import { ErrorState, LoadingSpinner, Modal } from "./ui";

const KIND_LABELS = {
  problem: "Coding Practice Question",
  assignment: "Assignment",
  coding_test: "Coding Test",
  practical: "Academic Practical",
};

/**
 * Confirmation modal for Archiving or Permanently Deleting academic content.
 * Shows live impact counts (assigned students, submissions, evaluations, attachments,
 * reclaimable storage), keeps both Archive and Permanently Delete clearly available,
 * and enforces explicit confirmation + optional report export when student records exist.
 */
export default function ActivityDeleteModal({ kind, item, onClose, onDeleted }) {
  const [impact, setImpact] = useState(null);
  const [loadingImpact, setLoadingImpact] = useState(true);
  const [busyMode, setBusyMode] = useState(null); // "archive" | "permanent" | null
  const [confirmPermanent, setConfirmPermanent] = useState(false);
  const [showExportModal, setShowExportModal] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    let active = true;
    fetchContentImpact(kind, item.id)
      .then((res) => {
        if (!active) return;
        setImpact(res);
        setLoadingImpact(false);
      })
      .catch((err) => {
        if (!active) return;
        setError(err.message);
        setLoadingImpact(false);
      });
    return () => {
      active = false;
    };
  }, [kind, item.id]);

  const runDelete = async (permanent) => {
    setBusyMode(permanent ? "permanent" : "archive");
    setError(null);
    try {
      let res;
      if (kind === "problem") res = await deleteProblem(item.id, permanent);
      else if (kind === "assignment") res = await deleteAssignment(item.id, permanent);
      else if (kind === "coding_test") res = await deleteCodingTest(item.id, permanent);
      else res = await deletePractical(item.id, permanent);
      onDeleted?.(res?.message || (permanent ? "Permanently deleted." : "Archived successfully."));
      onClose();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusyMode(null);
    }
  };

  const title =
    kind === "practical" ? `Practical ${item.practical_number}: ${item.title}` : item.title;

  const canPerm = Boolean(impact?.can_permanently_delete);
  const hasRecords = Boolean(impact?.has_student_records);
  const permReady = canPerm && (!hasRecords || confirmPermanent) && !loadingImpact && !busyMode;

  return (
    <>
      <Modal
        title={`Archive or Permanently Delete ${KIND_LABELS[kind] || "Activity"}`}
        icon={<AlertTriangle size={18} color="#d97706" />}
        onClose={onClose}
        disableClose={Boolean(busyMode)}
        maxWidth={580}
        footer={
          <>
            <button type="button" className="btn btn-outline" onClick={onClose} disabled={Boolean(busyMode)}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-warning"
              onClick={() => runDelete(false)}
              disabled={loadingImpact || Boolean(busyMode)}
            >
              <Archive size={14} /> {busyMode === "archive" ? "Archiving…" : "Archive (Safe)"}
            </button>
            <button
              type="button"
              className="btn btn-danger"
              onClick={() => runDelete(true)}
              disabled={!permReady}
              title={
                !canPerm
                  ? impact?.block_reason || "Permanent deletion is currently blocked."
                  : hasRecords && !confirmPermanent
                  ? "Tick the confirmation box above to permanently delete student records."
                  : "Permanently delete this activity and its exclusive records"
              }
            >
              <Trash2 size={14} /> {busyMode === "permanent" ? "Deleting…" : "Permanently Delete"}
            </button>
          </>
        }
      >
        <div style={{ fontWeight: 700, fontSize: 15 }}>{title}</div>

        {loadingImpact ? (
          <LoadingSpinner label="Checking student submissions, marks, and dependencies…" />
        ) : impact ? (
          <>
            <div
              style={{
                padding: 12,
                borderRadius: 8,
                background: "var(--bg-subtle, #f8fafc)",
                border: "1px solid var(--border-light)",
                fontSize: 13,
                display: "grid",
                gridTemplateColumns: "1fr 1fr",
                gap: 8,
              }}
            >
              {"assigned_students" in impact && (
                <div>Assigned Students: <strong>{impact.assigned_students}</strong></div>
              )}
              {"submissions_count" in impact && (
                <div>Student Submissions: <strong>{impact.submissions_count}</strong></div>
              )}
              {"evaluated_count" in impact && (
                <div>Evaluated Records: <strong>{impact.evaluated_count}</strong></div>
              )}
              {"attachments_count" in impact && (
                <div>Uploaded Attachments: <strong>{impact.attachments_count}</strong></div>
              )}
              {"completed_attempts" in impact && (
                <div>Completed Attempts: <strong>{impact.completed_attempts}</strong></div>
              )}
              {"in_progress_attempts" in impact && (
                <div>Active In-Progress Attempts: <strong>{impact.in_progress_attempts}</strong></div>
              )}
              {"referenced_by_assignments" in impact && (
                <div>Referenced by Assignments: <strong>{impact.referenced_by_assignments}</strong></div>
              )}
              {"referenced_by_tests" in impact && (
                <div>Referenced by Coding Tests: <strong>{impact.referenced_by_tests}</strong></div>
              )}
              {"referenced_by_practicals" in impact && (
                <div>Referenced by Practicals: <strong>{impact.referenced_by_practicals}</strong></div>
              )}
              {"estimated_reclaimable_mb" in impact && (
                <div>Est. Reclaimable Storage: <strong>{impact.estimated_reclaimable_mb} MB</strong></div>
              )}
            </div>

            <div
              style={{
                padding: "10px 12px",
                borderRadius: 8,
                background: "#fffbeb",
                border: "1px solid #fde68a",
                color: "#92400e",
                fontSize: 12.5,
              }}
            >
              <strong>Archive (Recommended to keep marks):</strong> Hides this item from active student lists while preserving all submissions, marks, and historical reports.
            </div>

            {!canPerm && impact.block_reason ? (
              <div className="alert-banner error" style={{ fontSize: 12.5 }}>
                <div className="alert-banner-content">
                  <AlertTriangle size={16} style={{ flexShrink: 0 }} />
                  <span><strong>Permanent Deletion Blocked:</strong> {impact.block_reason}</span>
                </div>
              </div>
            ) : (
              <div
                style={{
                  padding: "12px 14px",
                  borderRadius: 8,
                  background: "#fef2f2",
                  border: "1px solid #fca5a5",
                  color: "#7f1d1d",
                  fontSize: 12.5,
                  display: "flex",
                  flexDirection: "column",
                  gap: 10,
                }}
              >
                <div>
                  <strong>Permanent Delete (Irreversible):</strong> Removes this {KIND_LABELS[kind]?.toLowerCase()} and its exclusive submissions, marks, attachments, and evaluation records to reclaim database storage. Shared questions and unrelated student records remain untouched.
                </div>

                {hasRecords && (
                  <>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                      <span>Want to keep a copy of student marks before deleting?</span>
                      <button
                        type="button"
                        className="btn btn-outline btn-sm"
                        onClick={() => setShowExportModal(true)}
                      >
                        <Download size={13} /> Export Report First
                      </button>
                    </div>
                    <label style={{ display: "flex", alignItems: "flex-start", gap: 8, fontWeight: 600, cursor: "pointer" }}>
                      <input
                        type="checkbox"
                        checked={confirmPermanent}
                        onChange={(e) => setConfirmPermanent(e.target.checked)}
                      />
                      <span>
                        I understand that all student submissions and marks belonging exclusively to this activity will be permanently deleted and cannot be recovered.
                      </span>
                    </label>
                  </>
                )}
              </div>
            )}
          </>
        ) : null}

        <ErrorState message={error} onDismiss={() => setError(null)} />
      </Modal>

      {showExportModal && (
        <ExportReportsModal
          scope="class"
          onClose={() => setShowExportModal(false)}
        />
      )}
    </>
  );
}
