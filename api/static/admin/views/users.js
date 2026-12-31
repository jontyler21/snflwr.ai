// views/users.js — Parent Accounts & Atomic Family Provisioning.

import { apiJson } from '../core/api.js';
import { clear, el, emptyStateEl, fmtDate, loadingEl, tableArea, timeAgo, withIcon } from '../core/dom.js';
import { announceWhenSettled } from '/dashboard/static/core/a11y.js';
import { confirmDialog, mkGradeSelect, mkInput, openModal, paginationBar, showErr } from '../components/modal.js';
import { toast, toastDeleted } from '../components/toast.js';

const PAGE_SIZE = 50;

function showAddParentModal(onCreated) {
  const errBox = el('div');
  let form = null;

  openModal({
    title: 'Add New Parent',
    buildBody: ({ close }) => {
      form = el('form', { id: 'add-parent-form', novalidate: true }, [
        el('div', { class: 'modal-body' }, [
          errBox,
          mkInput('Full Name', 'text', 'add-parent-name', '', { required: true }),
          mkInput('Email Address', 'email', 'add-parent-email', '', { required: true }),
          mkInput('Temporary Password', 'password', 'add-parent-pass', '', { required: true, minlength: 8 }),
          el('div', {
            class: 'hint',
            text: 'Parent will sign in with this email and password at the Parent Dashboard (/dashboard).',
          }),
        ]),
      ]);

      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        clear(errBox);
        const [nameInput, emailInput, passInput] = ['name', 'email', 'pass'].map((part) =>
          document.getElementById('add-parent-' + part));
        const name = nameInput.value.trim();
        const email = emailInput.value.trim();
        const password = passInput.value;

        if (!name || !email || !password) {
          showErr(errBox, 'All fields are required.', !name ? nameInput : !email ? emailInput : passInput);
          return;
        }
        if (password.length < 8) {
          showErr(errBox, 'Password must be at least 8 characters.', passInput);
          return;
        }

        const saveBtn = document.getElementById('save-parent-btn');
        saveBtn.disabled = true;
        saveBtn.textContent = 'Creating…';
        try {
          await apiJson('POST', '/api/admin/accounts', { name, email, password });
          close();
          toast('Parent account created', 'success');
          onCreated();
        } catch (err) {
          showErr(errBox, err.message || 'Creation failed.');
          saveBtn.disabled = false;
          saveBtn.textContent = 'Create Parent';
        }
      });
      return form;
    },
    buildFooter: ({ close }) => {
      const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
      const saveBtn = el('button', {
        class: 'btn btn-primary',
        id: 'save-parent-btn',
        type: 'submit',
        form: 'add-parent-form',
        text: 'Create Parent',
      });
      cancelBtn.addEventListener('click', close);
      return el('div', { class: 'modal-footer' }, [cancelBtn, saveBtn]);
    },
  });
}

function showFamilyCredentialsModal(result) {
  const lines = [
    `Parent Dashboard (/dashboard):`,
    `  Username: ${result.parent_username}`,
    `  Temp Password: ${result.parent_temp_password}`,
    '',
    'Student Chat Logins:',
    ...(result.children || []).map(
      (c) => c.owui_password
        ? `  - ${c.name}: ${c.owui_email || c.owui_username} / ${c.owui_password}`
        : `  - ${c.name}: under 13. The parent confirms consent in the dashboard, then makes the login there.`
    ),
  ];
  const summaryText = lines.join('\n');

  openModal({
    title: 'Family Provisioned — Save Credentials',
    wide: true,
    startAtTop: true,
    buildBody: () => el('div', { class: 'modal-body' }, [
      el('div', {
        class: 'msg msg-warning',
        text: 'Copy these temporary credentials now — passwords are only shown once.',
      }),
      el('pre', { class: 'cred-box', text: summaryText }),
    ]),
    buildFooter: ({ close }) => {
      const copyBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Copy Credentials' });
      copyBtn.addEventListener('click', () => {
        if (navigator.clipboard) {
          navigator.clipboard.writeText(summaryText)
            .then(() => toast('Credentials copied to clipboard', 'success'))
            .catch(() => toast('Could not copy credentials', 'error'));
        }
      });
      const doneBtn = el('button', { class: 'btn btn-primary', type: 'button', text: 'Done' });
      doneBtn.addEventListener('click', close);
      return el('div', { class: 'modal-footer' }, [copyBtn, doneBtn]);
    },
  });
}

function showProvisionFamilyModal(onCreated) {
  const errBox = el('div');
  const childrenList = el('div', { class: 'family-children-list' });
  let childSeq = 0;

  function addChildRow() {
    const idx = ++childSeq;
    const row = el('div', {
      class: 'family-child-row', 'data-child-row': String(idx), role: 'group', 'aria-label': 'Child ' + idx,
    });
    const removeBtn = el('button', {
      class: 'btn btn-sm btn-ghost',
      type: 'button',
      text: 'Remove',
      'aria-label': 'Remove child ' + idx,
    });
    removeBtn.addEventListener('click', () => row.remove());

    row.appendChild(
      el('div', { class: 'family-child-head' }, [
        el('strong', { text: 'Child #' + idx }),
        removeBtn,
      ])
    );
    row.appendChild(mkInput('Child Name', 'text', `fam-child-name-${idx}`, ''));
    row.appendChild(
      el('div', { class: 'form-row' }, [
        mkInput('Birthdate', 'date', `fam-child-dob-${idx}`, ''),
        mkGradeSelect('Grade', `fam-child-grade-${idx}`, ''),
      ])
    );
    childrenList.appendChild(row);
  }

  openModal({
    title: 'Provision Family (Parent + Children)',
    wide: true,
    buildBody: ({ close }) => {
      const addChildBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: '+ Add Child' });
      addChildBtn.addEventListener('click', () => {
        addChildRow();
        document.getElementById('fam-child-name-' + childSeq).focus();
      });
      addChildRow();

      const form = el('form', { id: 'provision-family-form', novalidate: true }, [
        el('div', { class: 'modal-body' }, [
          errBox,
          el('div', { class: 'modal-section-label', text: 'Parent Account' }),
          mkInput('Parent Name', 'text', 'fam-parent-name', '', { required: true }),
          el('div', { class: 'form-row' }, [
            mkInput('Parent Email', 'email', 'fam-parent-email', '', { required: true }),
            mkInput('Phone (optional)', 'tel', 'fam-parent-phone', ''),
          ]),
          el('div', { class: 'modal-section-row' }, [
            el('div', { class: 'modal-section-label', text: 'Children (Chat Login + Safety Profile)' }),
            addChildBtn,
          ]),
          childrenList,
        ]),
      ]);

      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        clear(errBox);
        const pName = document.getElementById('fam-parent-name').value.trim();
        const pEmail = document.getElementById('fam-parent-email').value.trim();
        const pPhone = document.getElementById('fam-parent-phone').value.trim();

        if (!pName || !pEmail) {
          showErr(
            errBox,
            'Parent name and email are required.',
            document.getElementById(pName ? 'fam-parent-email' : 'fam-parent-name')
          );
          return;
        }

        const children = [];
        for (const row of childrenList.querySelectorAll('[data-child-row]')) {
          const idx = row.getAttribute('data-child-row');
          const cName = document.getElementById(`fam-child-name-${idx}`).value.trim();
          const cDob = document.getElementById(`fam-child-dob-${idx}`).value.trim();
          const cGrade = document.getElementById(`fam-child-grade-${idx}`).value;
          if (!cName && !cDob && !cGrade) continue;
          if (!cName || !cDob || !cGrade) {
            const missing = !cName ? 'name' : !cDob ? 'dob' : 'grade';
            showErr(
              errBox,
              'Each child row needs a name, birthdate, and grade.',
              document.getElementById(`fam-child-${missing}-${idx}`)
            );
            return;
          }
          children.push({ name: cName, birthdate: cDob, grade: cGrade });
        }

        const btn = document.getElementById('provision-family-btn');
        btn.disabled = true;
        btn.textContent = 'Provisioning…';
        try {
          const res = await apiJson('POST', '/api/admin/families', {
            parent: { name: pName, email: pEmail, phone: pPhone || null },
            children,
          });
          close();
          toast('Family provisioned successfully', 'success');
          showFamilyCredentialsModal(res);
          onCreated();
        } catch (err) {
          showErr(errBox, err.message || 'Provisioning failed (all changes rolled back).');
          btn.disabled = false;
          btn.textContent = 'Provision Family';
        }
      });
      return form;
    },
    buildFooter: ({ close }) => {
      const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
      const saveBtn = el('button', {
        class: 'btn btn-primary',
        id: 'provision-family-btn',
        type: 'submit',
        form: 'provision-family-form',
        text: 'Provision Family',
      });
      cancelBtn.addEventListener('click', close);
      return el('div', { class: 'modal-footer' }, [cancelBtn, saveBtn]);
    },
  });
}

function showEditParentModal(acct, onSaved) {
  const errBox = el('div');

  openModal({
    title: 'Edit Parent: ' + (acct.name || acct.email),
    buildBody: ({ close }) => {
      const activeCheck = el('input', {
        type: 'checkbox',
        id: 'edit-parent-active',
        checked: Boolean(acct.is_active),
      });
      const form = el('form', { id: 'edit-parent-form', novalidate: true }, [
        el('div', { class: 'modal-body' }, [
          errBox,
          mkInput('Full Name', 'text', 'edit-parent-name', acct.name || ''),
          mkInput('Email Address', 'email', 'edit-parent-email', acct.email === '[encrypted]' ? '' : (acct.email || '')),
          el('div', { class: 'form-group checkbox-group' }, [
            activeCheck,
            el('label', { for: 'edit-parent-active', text: 'Account active' }),
          ]),
        ]),
      ]);

      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        clear(errBox);
        const name = document.getElementById('edit-parent-name').value.trim();
        const email = document.getElementById('edit-parent-email').value.trim();
        const is_active = activeCheck.checked;

        const payload = { is_active };
        if (name) payload.name = name;
        if (email) payload.email = email;

        const saveBtn = document.getElementById('save-edit-parent-btn');
        saveBtn.disabled = true;
        saveBtn.textContent = 'Saving…';
        try {
          await apiJson('PATCH', '/api/admin/accounts/' + encodeURIComponent(acct.parent_id), payload);
          close();
          toast('Parent account updated', 'success');
          onSaved();
        } catch (err) {
          showErr(errBox, err.message || 'Update failed.');
          saveBtn.disabled = false;
          saveBtn.textContent = 'Save Changes';
        }
      });
      return form;
    },
    buildFooter: ({ close }) => {
      const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
      const saveBtn = el('button', {
        class: 'btn btn-primary',
        id: 'save-edit-parent-btn',
        type: 'submit',
        form: 'edit-parent-form',
        text: 'Save Changes',
      });
      cancelBtn.addEventListener('click', close);
      return el('div', { class: 'modal-footer' }, [cancelBtn, saveBtn]);
    },
  });
}

export async function renderUsers(main) {
  let offset = 0;
  let searchQuery = '';
  let accounts = [];
  let total = 0;

  async function loadPage() {
    clear(main);
    main.appendChild(loadingEl('Loading parent accounts…'));
    try {
      const data = await apiJson('GET', `/api/admin/accounts?limit=${PAGE_SIZE}&offset=${offset}`);
      accounts = data.accounts || [];
      total = data.total != null ? data.total : accounts.length;
      draw();
    } catch (err) {
      clear(main);
      const retryBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Retry' });
      retryBtn.addEventListener('click', loadPage);
      main.appendChild(
        el('div', { class: 'msg msg-error msg-row', role: 'alert' }, [
          el('span', { text: 'Failed to load parent accounts: ' + err.message }),
          retryBtn,
        ])
      );
    }
  }

  function draw() {
    clear(main);

    const addParentBtn = el('button', { class: 'btn btn-primary', type: 'button', text: '+ Add Parent' });
    addParentBtn.addEventListener('click', () => showAddParentModal(loadPage));

    const provisionBtn = el('button', { class: 'btn btn-outline', type: 'button', }, withIcon('🏠', 'Provision Family'));
    provisionBtn.addEventListener('click', () => showProvisionFamilyModal(loadPage));

    const batchDelBtn = el('button', {
      class: 'btn btn-danger',
      id: 'delete-accounts-btn',
      type: 'button',
      text: 'Delete Selected',
      hidden: true,
    });

    main.appendChild(
      el('div', { class: 'page-header page-header-row' }, [
        el('div', {}, [
          el('h2', { text: 'Parent Accounts' }),
          el('p', { class: 'page-desc', text: `${total} registered parent ${total === 1 ? 'account' : 'accounts'}` }),
        ]),
        el('div', { class: 'header-actions' }, [provisionBtn, addParentBtn, batchDelBtn]),
      ])
    );

    const searchInput = el('input', {
      type: 'search',
      placeholder: 'Filter by name or email…',
      value: searchQuery,
      'aria-label': 'Filter parent accounts',
    });

    const selectAll = el('input', { type: 'checkbox', 'aria-label': 'Select all parent accounts' });
    const tbody = el('tbody');

    function syncBatchBtn() {
      const checked = tbody.querySelectorAll('.row-check-acct:checked').length;
      batchDelBtn.hidden = checked === 0;
      batchDelBtn.textContent = checked > 0 ? `Delete Selected (${checked})` : 'Delete Selected';
    }

    function renderRows() {
      clear(tbody);
      selectAll.checked = false;
      const q = searchQuery.trim().toLowerCase();
      const filtered = q
        ? accounts.filter((a) =>
            (a.name || '').toLowerCase().includes(q) ||
            (a.email || '').toLowerCase().includes(q)
          )
        : accounts;

      if (filtered.length === 0) {
        tbody.appendChild(
          el('tr', {}, [
            el('td', { colspan: '7' }, [emptyStateEl('👥', q ? 'No parents match that filter.' : 'No parent accounts yet.')]),
          ])
        );
        syncBatchBtn();
        return 0;
      }

      filtered.forEach((a) => {
        const cb = a.is_admin ? el('span') : el('input', {
          type: 'checkbox',
          class: 'row-check-acct',
          'data-id': a.parent_id,
          'aria-label': 'Select ' + (a.name || a.email),
        });
        cb.addEventListener('change', syncBatchBtn);

        const editBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Edit', 'aria-label': 'Edit ' + (a.name || a.email) });
        editBtn.addEventListener('click', () => showEditParentModal(a, loadPage));

        const delBtn = el('button', { class: 'btn btn-sm btn-danger', type: 'button', text: 'Delete', 'aria-label': 'Delete ' + (a.name || a.email) });
        delBtn.addEventListener('click', async () => {
          const ok = await confirmDialog({
            title: 'Delete parent account?',
            message: `Permanently delete ${a.name || a.email} and all linked child profiles? This cannot be undone.`,
            confirmText: 'Delete',
            danger: true,
          });
          if (!ok) return;
          try {
            const res = await apiJson('DELETE', '/api/admin/accounts/' + encodeURIComponent(a.parent_id));
            toastDeleted(res, 'Parent account deleted');
            loadPage();
          } catch (err) {
            toast(err.message || 'Delete failed', 'error');
          }
        });

        const statusBadges = [
          el('span', {
            class: 'badge ' + (a.is_active ? 'badge-active' : 'badge-inactive'),
            text: a.is_active ? 'Active' : 'Disabled',
          }),
          document.createTextNode(' '),
          ...(a.is_admin
            ? [el('span', { class: 'badge badge-verified', text: 'Administrator' }), document.createTextNode(' ')]
            : []),
          el('span', {
            class: 'badge ' + (a.email_verified ? 'badge-verified' : 'badge-unverified'),
            text: a.email_verified ? 'Verified' : 'Unverified',
          }),
        ];

        tbody.appendChild(
          el('tr', {}, [
            el('td', {}, [cb]),
            el('td', {}, [
              el('div', { class: 'cell-name', text: a.name || 'Unnamed' }),
              el('div', { class: 'cell-sub', text: a.email || '—' }),
            ]),
            el('td', { text: String(a.child_count || 0) }),
            el('td', {}, statusBadges),
            el('td', { class: 'cell-sub', text: timeAgo(a.last_login) }),
            el('td', { class: 'cell-sub', text: fmtDate(a.created_at) }),
            el('td', {}, [el('div', { class: 'td-actions' }, a.is_admin ? [editBtn] : [editBtn, delBtn])]),
          ])
        );
      });
      syncBatchBtn();
      return filtered.length;
    }

    selectAll.addEventListener('change', () => {
      tbody.querySelectorAll('.row-check-acct').forEach((c) => { c.checked = selectAll.checked; });
      syncBatchBtn();
    });

    // Non-destructive live filtering: only updates <tbody>, preserving focus and cursor.
    searchInput.addEventListener('input', () => {
      searchQuery = searchInput.value;
      const shown = renderRows();
      announceWhenSettled(shown === 1 ? '1 parent account' : shown + ' parent accounts');
    });

    batchDelBtn.addEventListener('click', async () => {
      const ids = Array.from(tbody.querySelectorAll('.row-check-acct:checked')).map((c) => c.getAttribute('data-id'));
      if (!ids.length) return;
      const ok = await confirmDialog({
        title: `Delete ${ids.length} parent account(s)?`,
        message: 'This permanently deletes the selected accounts and their child profiles. It cannot be undone.',
        confirmText: 'Delete Selected',
        danger: true,
      });
      if (!ok) return;
      try {
        const res = await apiJson('DELETE', '/api/admin/accounts', ids);
        toastDeleted(res, `Deleted ${ids.length} parent account(s)`);
        loadPage();
      } catch (err) {
        toast(err.message || 'Batch delete failed', 'error');
      }
    });

    const table = el('table', {}, [
      el('thead', {}, [
        el('tr', {}, [
          el('th', {}, [selectAll]),
          el('th', { text: 'Parent' }),
          el('th', { text: 'Children' }),
          el('th', { text: 'Status' }),
          el('th', { text: 'Last Login' }),
          el('th', { text: 'Created' }),
          el('th', { text: 'Actions' }),
        ]),
      ]),
      tbody,
    ]);

    const cardChildren = [
      el('div', { class: 'search-bar search-bar-top' }, [searchInput]),
      el('div', { class: 'card-body compact' }, [tableArea('Parent accounts', table)]),
    ];
    const pager = paginationBar({
      total,
      limit: PAGE_SIZE,
      offset,
      onPage: (next) => { offset = next; loadPage(); },
    });
    if (pager) cardChildren.push(pager);

    main.appendChild(el('div', { class: 'card' }, cardChildren));
    renderRows();
  }

  await loadPage();
}
