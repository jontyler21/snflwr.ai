// views/vault.js — Academic Study Vault view (SilverBullet-compatible working memory)
// Lets parents inspect, create, test working-memory retrieval, delete individual notes,
// open the bundled SilverBullet (MIT) Markdown vault, or wipe a child's vault (COPPA).

import { announce } from '../core/a11y.js';
import { apiRequest } from '../core/api.js';
import { getParentId, getToken } from '../core/session.js';
import { el, freshPane } from '../core/dom.js';
import { opensHere } from '../core/format.js';
import { card } from '../components/card.js';
import { confirmDialog } from '../components/confirm.js';
import { saveFile } from '../components/saveFile.js';
import { showToast } from '../components/toast.js';

const SUBJECTS = [
  'general',
  'math',
  'science',
  'english',
  'history',
  'social-studies',
  'computer-science',
  'foreign-language',
  'arts',
];

function formatDate(iso) {
  if (!iso) return '';
  try {
    return new Date(iso).toLocaleString();
  } catch (_) {
    return String(iso);
  }
}

function countText(count, one, many = one + 's') {
  return `${count} ${count === 1 ? one : many}`;
}

/** A link, or where the page opens when this device can't open it. */
function launcher(url, text) {
  if (!opensHere(url, window.location.hostname)) {
    return el('span', { class: 'settings-value', text: 'Opens only on the computer that runs snflwr.ai' });
  }
  return el('a', { class: 'btn btn-secondary btn-sm', href: url, target: '_blank', rel: 'noopener noreferrer', text });
}

export async function render(container, params = {}) {
  container.textContent = '';

  container.appendChild(
    el('div', { class: 'page-header' }, [
      el('h2', { text: 'Study Vault' }),
      el('p', {
        text: 'Notes about schoolwork that the tutor uses to help your child. Personal, health and emotional details are left out.',
      }),
    ])
  );

  const parentId = getParentId();
  let status = null;
  let appsStatus = null;
  let profiles = [];
  try {
    const [st, profResp, appsResp] = await Promise.all([
      apiRequest('GET', '/api/vault/status'),
      apiRequest('GET', '/api/profiles/parent/' + encodeURIComponent(parentId) + '?include_inactive=true'),
      apiRequest('GET', '/api/apps/status').catch(() => null),
    ]);
    status = st;
    appsStatus = appsResp;
    profiles = Array.isArray(profResp) ? profResp : profResp?.profiles || [];
  } catch (err) {
    container.appendChild(
      el('div', {
        class: 'msg-error',
        role: 'alert',
        text: 'Could not load Study Vault: ' + (err.message || String(err)),
      })
    );
    return;
  }

  // --- Vault Status & SilverBullet Sidecar Card ---
  const statusBody = el('div', { class: 'settings-section' });
  const sbUrl = (status && status.silverbullet_url) || 'http://localhost:3001';
  const badgeRow = el('div', { class: 'settings-row' }, [
    el('span', { class: 'settings-label', text: 'Study notes' }),
    el('span', {
      class: 'settings-value',
      text: status?.enabled ? 'On' : 'Off',
    }),
  ]);
  const statsRow = el('div', { class: 'settings-row' }, [
    el('span', { class: 'settings-label', text: 'Saved' }),
    el('span', {
      class: 'settings-value',
      text: countText(status?.total_notes ?? 0, 'note') + ' for ' + countText(status?.profiles_with_notes ?? 0, 'child', 'children'),
    }),
  ]);
  const actionsRow = el('div', { class: 'settings-row' }, [
    el('span', { class: 'settings-label', text: 'Notes editor' }),
    launcher(sbUrl, 'Open the notes editor ↗'),
  ]);
  statusBody.appendChild(badgeRow);
  statusBody.appendChild(statsRow);
  statusBody.appendChild(actionsRow);
  statusBody.appendChild(
    el('p', {
      class: 'settings-hint',
      text: 'The editor asks for a name and a password. Whoever runs snflwr.ai finds them in its settings file, in the line VAULT_AUTH_USER. The notes on this page work without it.',
    })
  );
  container.appendChild(card({ title: 'Study Notes', body: statusBody }));

  // --- Other tools that this install has. The gateway is how the page got here.
  const tools = (appsStatus?.apps || []).filter((a) => a.enabled && !['vault', 'proxy'].includes(a.id));
  if (tools.length) {
    const toolsBody = el('div', { class: 'settings-section' });
    for (const app of tools) {
      const rowWrap = el('div', { class: 'settings-section' }, [
        el('div', { class: 'settings-row' }, [
          el('strong', { text: app.name }),
          app.url ? launcher(app.url, 'Open ↗') : el('span', { class: 'settings-value', text: 'Part of the chat' }),
        ]),
        el('p', { class: 'settings-hint', text: app.description }),
      ]);
      rowWrap.style.borderBottom = '1px solid var(--border-color, #e2e8f0)';
      rowWrap.style.paddingBottom = '0.6rem';
      rowWrap.style.marginBottom = '0.6rem';
      toolsBody.appendChild(rowWrap);
    }
    container.appendChild(card({ title: 'More Learning Tools', body: toolsBody }));
  }

  if (!profiles.length) {
    container.appendChild(
      card({
        title: 'No Child Profiles Yet',
        body: el('p', {
          text: 'Create a child profile under Children to start saving academic study notes.',
        }),
      })
    );
    return;
  }

  let activeProfileId =
    (params && params.profile_id && profiles.some((p) => p.profile_id === params.profile_id)
      ? params.profile_id
      : profiles[0].profile_id);

  // --- Profile Selector & Notes Container ---
  const selectorGroup = el('div', { class: 'form-group' });
  selectorGroup.appendChild(el('label', { for: 'vault-profile-select', text: 'Select Child Profile' }));
  const selectEl = document.createElement('select');
  selectEl.id = 'vault-profile-select';
  for (const p of profiles) {
    const opt = document.createElement('option');
    opt.value = p.profile_id;
    opt.textContent = `${p.name} (Grade ${p.grade || '?'}, Age ${p.age ?? '?'})`;
    if (p.profile_id === activeProfileId) opt.selected = true;
    selectEl.appendChild(opt);
  }
  selectorGroup.appendChild(selectEl);

  const notesListContainer = el('div', { class: 'vault-notes-list' });
  const searchResultsContainer = el('div', { class: 'vault-search-results', 'aria-live': 'polite' });

  /** `spoken`: the parent picked another child and has to hear that the list changed. */
  async function refreshNotes({ spoken = false } = {}) {
    // Fixed for this load: the parent may pick another child before it ends.
    const profileId = activeProfileId;
    const pane = freshPane(notesListContainer);
    pane.appendChild(el('p', { class: 'settings-hint', text: 'Loading notes...' }));
    try {
      const data = await apiRequest('GET', `/api/vault/${encodeURIComponent(profileId)}/notes`);
      const notes = data?.notes || [];
      pane.textContent = '';
      if (spoken) announce(countText(notes.length, 'note'));

      if (!notes.length) {
        pane.appendChild(
          el('p', {
            class: 'settings-hint',
            text: 'No study notes yet for this child. You can add one below.',
          })
        );
        return;
      }

      for (const note of notes) {
        const metaText = [
          note.subject || 'general',
          ...(note.tags || []).map((t) => '#' + t),
          formatDate(note.updated_at),
        ]
          .filter(Boolean)
          .join(' · ');

        const delBtn = el('button', {
          type: 'button',
          class: 'btn btn-danger btn-sm',
          text: 'Delete',
          'aria-label': 'Delete note: ' + note.title,
        });
        delBtn.addEventListener('click', async () => {
          try {
            await apiRequest(
              'DELETE',
              `/api/vault/${encodeURIComponent(profileId)}/notes/${encodeURIComponent(note.note_id)}`
            );
            showToast('Study note deleted', 'success');
            await refreshNotes();
          } catch (err) {
            showToast(err.message || 'Delete failed', 'error');
          }
        });

        const itemChildren = [
          el('div', { class: 'settings-row' }, [
            el('h4', { text: note.title }),
            delBtn,
          ]),
          el('p', { class: 'settings-hint', text: metaText }),
          el('p', { text: note.content }),
        ];
        if (note.compliant === false) {
          itemChildren.push(
            el('p', {
              class: 'settings-hint is-error',
              text: `Held from tutor memory: ${note.compliance_note || 'Contains non-academic content'}`,
            })
          );
        }

        const itemEl = el('div', { class: 'settings-section' }, itemChildren);
        itemEl.style.borderBottom = '1px solid var(--border-color, #e2e8f0)';
        itemEl.style.paddingBottom = '0.75rem';
        itemEl.style.marginBottom = '0.75rem';
        pane.appendChild(itemEl);
      }

      async function downloadFlashcards(format, ext, btnEl) {
        const origText = btnEl.textContent;
        btnEl.disabled = true;
        btnEl.textContent = 'Exporting…';
        try {
          const resp = await fetch(
            `/api/vault/${encodeURIComponent(profileId)}/flashcards/export?format=${encodeURIComponent(format)}`,
            { headers: { Authorization: 'Bearer ' + (getToken() || '') } }
          );
          if (!resp.ok) {
            const errData = await resp.json().catch(() => ({}));
            throw new Error((errData && errData.detail) || `Export failed (${resp.status})`);
          }
          const blob = await resp.blob();
          saveFile(blob, `study_flashcards_${profileId.slice(0, 8)}.${ext}`);
          showToast(`Exported flashcards (.${ext})`, 'success');
        } catch (err) {
          showToast(err.message || 'Export failed', 'error');
        } finally {
          btnEl.disabled = false;
          btnEl.textContent = origText;
        }
      }

      const exportApkg = el('button', {
        type: 'button',
        class: 'btn btn-secondary',
        text: 'Export Anki Deck (.apkg)',
      });
      exportApkg.addEventListener('click', () => downloadFlashcards('apkg', 'apkg', exportApkg));

      const exportTsv = el('button', {
        type: 'button',
        class: 'btn btn-secondary',
        text: 'Export Flashcards (.tsv)',
      });
      exportTsv.addEventListener('click', () => downloadFlashcards('anki_tsv', 'tsv', exportTsv));
      const wipeBtn = el('button', {
        type: 'button',
        class: 'btn btn-danger',
        text: 'Clear All Notes for This Child (COPPA Delete)',
      });
      wipeBtn.addEventListener('click', async () => {
        const sure = await confirmDialog({
          title: 'Clear all notes?',
          message: 'Permanently delete every Study Vault note for this child?',
          confirmText: 'Delete permanently',
          danger: true,
        });
        if (!sure) return;
        try {
          await apiRequest('DELETE', `/api/vault/${encodeURIComponent(profileId)}`);
          showToast('Child Study Vault cleared', 'success');
          await refreshNotes();
        } catch (err) {
          showToast(err.message || 'Wipe failed', 'error');
        }
      });
      const footerActions = el('div', { class: 'settings-row' }, [
        exportApkg,
        exportTsv,
        wipeBtn,
      ]);
      footerActions.style.flexWrap = 'wrap';
      footerActions.style.gap = '0.5rem';
      pane.appendChild(footerActions);
    } catch (err) {
      pane.textContent = '';
      pane.appendChild(
        el('div', {
          class: 'msg-error',
          role: 'alert',
          text: 'Failed to load notes: ' + (err.message || String(err)),
        })
      );
    }
  }

  selectEl.addEventListener('change', async () => {
    activeProfileId = selectEl.value;
    searchResultsContainer.textContent = '';
    await refreshNotes({ spoken: true });
  });

  // --- Add Study Note Form ---
  const form = el('form', { class: 'settings-section' });
  const titleGroup = el('div', { class: 'form-group' });
  titleGroup.appendChild(el('label', { for: 'vault-note-title', text: 'Note Title' }));
  const titleInput = el('input', {
    id: 'vault-note-title',
    type: 'text',
    required: true,
    maxlength: 120,
    placeholder: 'e.g. Adding Fractions with Unlike Denominators',
  });
  titleGroup.appendChild(titleInput);

  const subjectGroup = el('div', { class: 'form-group' });
  subjectGroup.appendChild(el('label', { for: 'vault-note-subject', text: 'Subject' }));
  const subjectSelect = document.createElement('select');
  subjectSelect.id = 'vault-note-subject';
  for (const s of SUBJECTS) {
    const opt = document.createElement('option');
    opt.value = s;
    opt.textContent = s;
    subjectSelect.appendChild(opt);
  }
  subjectGroup.appendChild(subjectSelect);

  const tagsGroup = el('div', { class: 'form-group' });
  tagsGroup.appendChild(el('label', { for: 'vault-note-tags', text: 'Tags (comma-separated)' }));
  const tagsInput = el('input', {
    id: 'vault-note-tags',
    type: 'text',
    placeholder: 'e.g. fractions, grade-5, exam-prep',
  });
  tagsGroup.appendChild(tagsInput);

  const bodyGroup = el('div', { class: 'form-group' });
  bodyGroup.appendChild(el('label', { for: 'vault-note-body', text: 'Academic Study Note (Markdown)' }));
  const bodyInput = document.createElement('textarea');
  bodyInput.id = 'vault-note-body';
  bodyInput.rows = 4;
  bodyInput.required = true;
  bodyInput.placeholder = 'Write formulas, vocabulary, worked examples, or study tips...';
  bodyGroup.appendChild(bodyInput);

  const formStatus = el('p', { class: 'settings-hint', 'aria-live': 'polite', text: '' });
  const saveBtn = el('button', { type: 'submit', class: 'btn btn-primary', text: 'Save to Study Vault' });

  form.appendChild(titleGroup);
  form.appendChild(subjectGroup);
  form.appendChild(tagsGroup);
  form.appendChild(bodyGroup);
  form.appendChild(saveBtn);
  form.appendChild(formStatus);

  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    formStatus.classList.remove('is-error', 'is-success');
    formStatus.textContent = 'Validating and saving...';
    const tags = tagsInput.value
      .split(',')
      .map((t) => t.trim())
      .filter(Boolean);
    try {
      await apiRequest('POST', `/api/vault/${encodeURIComponent(activeProfileId)}/notes`, {
        title: titleInput.value.trim(),
        subject: subjectSelect.value,
        tags,
        content: bodyInput.value.trim(),
      });
      titleInput.value = '';
      tagsInput.value = '';
      bodyInput.value = '';
      formStatus.classList.add('is-success');
      formStatus.textContent = 'Saved.';
      showToast('Study note saved', 'success');
      await refreshNotes();
    } catch (err) {
      formStatus.classList.add('is-error');
      const detail = err?.detail?.message || err?.message || 'Note rejected by compliance filter.';
      formStatus.textContent = detail;
    }
  });

  // --- Working-Memory Retrieval Preview ---
  const searchForm = el('form', { class: 'settings-section' });
  const searchGroup = el('div', { class: 'form-group' });
  searchGroup.appendChild(
    el('label', {
      for: 'vault-search-q',
      text: 'Test Working-Memory Retrieval (see what the tutor pulls for a question)',
    })
  );
  const searchInput = el('input', {
    id: 'vault-search-q',
    type: 'text',
    placeholder: 'e.g. How do I add 1/3 + 1/4?',
  });
  searchGroup.appendChild(searchInput);
  searchForm.appendChild(searchGroup);
  searchForm.appendChild(
    el('button', { type: 'submit', class: 'btn btn-secondary', text: 'Preview Retrieval' })
  );
  searchForm.appendChild(searchResultsContainer);

  searchForm.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const q = searchInput.value.trim();
    if (!q) return;
    const pane = freshPane(searchResultsContainer);
    pane.appendChild(el('p', { class: 'settings-hint', text: 'Searching...' }));
    try {
      const res = await apiRequest(
        'GET',
        `/api/vault/${encodeURIComponent(activeProfileId)}/search?q=${encodeURIComponent(q)}`
      );
      pane.textContent = '';
      const hits = res?.hits || [];
      if (!hits.length) {
        pane.appendChild(
          el('p', { class: 'settings-hint', text: 'No matching academic notes for that question.' })
        );
        return;
      }
      for (const h of hits) {
        pane.appendChild(
          el('p', {
            class: 'settings-hint is-success',
            text: `Matched "${h.title}" (${h.subject}, score ${h.score}): ${h.excerpt}`,
          })
        );
      }
    } catch (err) {
      pane.textContent = '';
      pane.appendChild(
        el('p', { class: 'settings-hint is-error', text: err.message || 'Search failed' })
      );
    }
  });

  const childSection = el('div', {}, [selectorGroup, notesListContainer]);
  container.appendChild(card({ title: "Child's Academic Notes", body: childSection }));
  container.appendChild(card({ title: 'Add Academic Note', body: form }));
  container.appendChild(card({ title: 'Working-Memory Retrieval Preview', body: searchForm }));

  await refreshNotes();
}
