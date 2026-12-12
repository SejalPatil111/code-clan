export function defaultPenaltyForm(activityType = "assignment") {
  if (activityType === "coding_test") {
    return {
      enabled: false,
      grace_minutes: 0,
      penalty_percent: 10,
      period_hours: 24,
      max_penalty_percent: 100,
      xp_penalty_per_period: 0,
      max_xp_penalty: 0,
      missed_xp_penalty: 0,
      allow_late_submission: false,
      final_deadline: "",
    };
  }
  return {
    enabled: false,
    grace_minutes: 0,
    penalty_percent: 5,
    period_hours: 24,
    max_penalty_percent: 25,
    xp_penalty_per_period: 0,
    max_xp_penalty: 0,
    missed_xp_penalty: 0,
    allow_late_submission: true,
    final_deadline: "",
  };
}

export function normalizePenaltyForApi(form) {
  if (!form) return null;
  return {
    enabled: Boolean(form.enabled),
    grace_minutes: Math.max(0, Number(form.grace_minutes) || 0),
    penalty_percent: Math.max(0, Math.min(100, Number(form.penalty_percent) || 0)),
    period_hours: Math.max(0.25, Number(form.period_hours) || 24),
    max_penalty_percent: Math.max(0, Math.min(100, Number(form.max_penalty_percent) || 0)),
    xp_penalty_per_period: Math.max(0, Number(form.xp_penalty_per_period) || 0),
    max_xp_penalty: Math.max(0, Number(form.max_xp_penalty) || 0),
    missed_xp_penalty: Math.max(0, Number(form.missed_xp_penalty) || 0),
    allow_late_submission: Boolean(form.allow_late_submission),
    final_deadline: form.final_deadline ? new Date(form.final_deadline).toISOString() : null,
  };
}
