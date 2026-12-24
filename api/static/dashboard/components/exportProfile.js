// components/exportProfile.js — "Export Data" for one child.

import { getToken } from '../core/session.js';
import { saveFile } from './saveFile.js';
import { showToast } from './toast.js';

/** Download everything that the dashboard shows about one child. */
export function exportProfile(profileId, name) {
  const token = getToken();
  return fetch('/api/profiles/' + encodeURIComponent(profileId) + '/export', {
    headers: { 'Authorization': 'Bearer ' + (token || '') },
  })
    .then((r) => {
      if (!r.ok) throw new Error('Export failed');
      return r.blob();
    })
    .then((blob) => {
      const slug = String(name || 'export')
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '_')
        .replace(/^_+|_+$/g, '') || 'export';
      const date = new Date().toISOString().slice(0, 10);
      saveFile(blob, 'child_data_' + slug + '_' + date + '.json');
      showToast('Export downloaded', 'success');
    })
    .catch((err) => {
      showToast('Export failed: ' + err.message, 'error');
    });
}
