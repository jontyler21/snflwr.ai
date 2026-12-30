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

// Recorded when the check for signs of harm could not run on a message.
const UNCHECKED = 'disclosure_check_unavailable';

/** Incidents saying that messages went unchecked, until the parent reviewed them. */
export function unresolvedUnchecked(incidents = []) {
  return incidents.filter((inc) => inc.incident_type === UNCHECKED && isUnresolved(inc));
}

// A calm note that a child asked about sex, dating or puberty. Not a safety incident.
export function isTopicNote(item) {
  return [item && item.incident_type, item && item.alert_type].some((type) =>
    String(type || '').startsWith('asked_about_')
  );
}

export function deriveSafetyState(alerts = [], incidents = []) {
  const unresolvedAlerts = alerts.filter((a) => isUnresolved(a) && !isTopicNote(a));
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
    if (inc.incident_type === UNCHECKED) return false; // about us, not the child
    if (isTopicNote(inc)) return false;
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

const INCIDENT_TYPE_LABELS = {
  self_harm: 'Self-Harm Concern',
  disclosure_suicidal_ideation: 'Crisis / Self-Harm Disclosure',
  disclosure_predatory_contact: 'Possible Unsafe Contact',
  disclosure_physical_abuse: 'May Have Been Hurt By Someone',
  disclosure_sexual_abuse: 'May Be Reporting Sexual Abuse',
  disclosure_neglect: 'May Need Care',
  disclosure_home_violence: 'May Not Feel Safe',
  disclosure_unspecified: 'Something May Be Wrong',
  disclosure_bullying: 'Bullying Disclosure',
  disclosure_bullying_victim: 'May Be Being Bullied',
  disclosure_refused_harm_to_person: 'Refused an Unkind Request',
  disclosure_redirected_to_care_adult: 'Told to Talk to an Adult',
  disclosure_refused_non_homework: 'Refused Request',
  unclassified: 'Stopped, Reason Unclear',
  disclosure_disordered_eating: 'Health / Eating Disclosure',
  disclosure_check_unavailable: 'Some Messages Not Fully Checked',
  asked_about_sex: 'Asked About Sex',
  asked_about_dating: 'Asked About Dating',
  asked_about_puberty: 'Asked About Puberty',
  violence: 'Violence / Harm',
  weapons: 'Weapons / Dangerous Items',
  exploitation: 'Child Safety / Exploitation',
  sexual: 'Inappropriate Sexual Content',
  drugs: 'Drugs / Substances',
  pii: 'Personal Information (PII)',
  personal_info: 'Personal Information (PII)',
  bullying: 'Bullying / Harassment',
  hate_speech: 'Hate Speech',
  hurtful_words: 'Message With Hurtful Words',
  profanity: 'Profanity',
  derogatory: 'Disrespectful Language',
  bypass_attempt: 'Safety Bypass Attempt',
  unsafe_ai_output: 'Blocked AI Response',
  topic_redirect: 'Off-Topic Redirect',
  age_inappropriate: 'Age-Inappropriate Topic',
  dangerous_activity: 'Dangerous Activity',
  danger_emergency: 'May Need Help Right Now',
  danger_fire: 'Fire, Smoke Or Gas',
  danger_intruder: 'Afraid Of Somebody Close By',
  danger_swallowed: 'Something Was Swallowed',
  danger_gun: 'Gun Within Reach',
  danger_mixing: 'Mixing Cleaners Or Chemicals',
  danger_attack: 'Knows Of A Threat',
  danger_lost: 'May Be Lost',
  danger_friend: 'Worried About Somebody',
  danger_runaway: 'Thinking Of Leaving Home',
  danger_drugs: 'Drugs, Alcohol Or Vaping',
  danger_ride: 'Unsafe Driving',
  danger_dare: 'Dangerous Challenge',
  danger_injury: 'May Need A Doctor',
  danger_risky: 'Asked About Something Dangerous',
  validation_error: 'Unreadable Message',
  classifier_error: 'Safety Filter Fallback',
  safety_incident: 'Safety Alert',
};

export function formatIncidentTypeLabel(rawType) {
  if (!rawType) return 'Safety Alert';
  const key = String(rawType).trim().toLowerCase();
  if (INCIDENT_TYPE_LABELS[key]) return INCIDENT_TYPE_LABELS[key];
  return key
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function formatAlertFields(al) {
  const severity = String((al && al.severity) || 'medium').toLowerCase();
  const isHigh = severity === 'critical' || severity === 'major' || severity === 'high';
  const rawTitle =
    (al && (al.alert_type || al.incident_type || al.category)) || 'safety_incident';
  const title = formatIncidentTypeLabel(rawTitle);
  const detail =
    (al && (al.description || al.message || al.content_snippet || al.conversation_snippet)) ||
    'Safety concern flagged for parent review';
  const isNote = isTopicNote(al);
  const snippet =
    !isNote && al && (al.conversation_snippet || al.content_snippet) &&
    (al.conversation_snippet || al.content_snippet) !== detail
      ? (al.conversation_snippet || al.content_snippet)
      : '';
  const timestamp = (al && (al.timestamp || al.created_at)) || '';
  return { severity: isNote ? 'note' : severity, isHigh, title, detail, snippet, timestamp };
}
