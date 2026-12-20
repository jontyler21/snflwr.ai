function isUnresolved(item) {
  if (item.resolved === true || item.is_resolved === true) return false;
  if (item.resolved_at) return false; // non-empty timestamp => resolved
  return true;
}

function isCrisis(item) {
  // Real severities are 'critical' | 'major' | 'minor' (backend Severity enum);
  // 'critical' is the most urgent and drives the red "immediate action" banner.
  // ('crisis' kept as a defensive alias in case any caller uses it.)
  const sev = String(item.severity || '').toLowerCase();
  if (sev === 'critical' || sev === 'crisis') return true;
  // Incidents flag escalation via `incident_type` (e.g. "escalating_requests");
  // also check category/type for robustness against alert shapes.
  const hay = `${item.incident_type || ''} ${item.category || ''} ${item.type || ''}`.toLowerCase();
  return hay.includes('crisis') || hay.includes('escalat');
}

function parseMetadata(meta) {
  if (!meta) return null;
  if (typeof meta === 'object') return meta;
  if (typeof meta === 'string') {
    try {
      return JSON.parse(meta);
    } catch {
      return null;
    }
  }
  return null;
}

export function deriveSafetyState(alerts = [], incidents = []) {
  const unresolvedAlerts = alerts.filter(isUnresolved);
  const coveredIncidentIds = new Set(
    unresolvedAlerts
      .map((a) => a && a.related_incident_id)
      .filter((id) => id != null && id !== '')
      .map((id) => String(id))
  );
  // A single blocked crisis turn writes both a disclosure incident (which alerts
  // the parent) and a companion safety-block incident with paired_with_disclosure.
  // Avoid counting the companion row as a second flag when the disclosure alert
  // for that child is already counted above.
  const disclosureAlertProfiles = new Set(
    unresolvedAlerts
      .filter((a) => String((a && a.alert_type) || '').toLowerCase().startsWith('disclosure_'))
      .map((a) => (a && a.profile_id != null ? String(a.profile_id) : '*'))
  );
  const unresolvedIncidents = incidents.filter((inc) => {
    if (!isUnresolved(inc)) return false;
    if (inc && inc.incident_id != null && coveredIncidentIds.has(String(inc.incident_id))) {
      return false;
    }
    const meta = parseMetadata(inc && inc.metadata);
    if (meta && meta.paired_with_disclosure === true && disclosureAlertProfiles.size > 0) {
      const pid = inc && inc.profile_id != null ? String(inc.profile_id) : '*';
      if (disclosureAlertProfiles.has(pid) || disclosureAlertProfiles.has('*')) {
        return false;
      }
    }
    return true;
  });
  // Crisis/attention are derived from UNRESOLVED items only: a resolved critical
  // incident from the past must not pin the dashboard to a permanent red state.
  // The "never show all-clear while something is unresolved" guarantee still
  // holds because attentionCount counts every unresolved item regardless.
  const unresolved = [...unresolvedAlerts, ...unresolvedIncidents];
  const attentionCount = unresolved.length;
  const hasCrisis = unresolved.some(isCrisis);
  let level = 'clear';
  if (hasCrisis) level = 'crisis';
  else if (attentionCount > 0) level = 'attention';
  return { level, attentionCount, hasCrisis };
}

export function formatAlertFields(al) {
  const severity = String((al && al.severity) || 'medium').toLowerCase();
  const isHigh = severity === 'critical' || severity === 'major' || severity === 'high';
  const title =
    (al && (al.alert_type || al.incident_type || al.category)) || 'Safety Alert';
  const detail =
    (al && (al.description || al.message || al.content_snippet || al.conversation_snippet)) ||
    'Safety concern flagged for parent review';
  const snippet =
    al && (al.conversation_snippet || al.content_snippet) &&
    (al.conversation_snippet || al.content_snippet) !== detail
      ? (al.conversation_snippet || al.content_snippet)
      : '';
  const timestamp = (al && (al.timestamp || al.created_at)) || '';
  return { severity, isHigh, title, detail, snippet, timestamp };
}
