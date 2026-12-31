// views/updates.js — Admin System & Package Updater view (zero innerHTML, strict CSP).

import { apiJson } from '../core/api.js';
import { clear, el, emptyStateEl, fmtTime, loadingEl, tableArea, withIcon } from '../core/dom.js';
import { toast } from '../components/toast.js';
import { updateCheckCard } from '../components/updateBanner.js';

function copyText(text, label) {
  if (!navigator.clipboard) {
    toast('Clipboard API unavailable', 'error');
    return;
  }
  navigator.clipboard
    .writeText(text)
    .then(() => toast(label + ' copied', 'success'))
    .catch(() => toast('Could not copy command', 'error'));
}

function statCard(label, value, sub, accent) {
  return el('div', { class: 'stat-card accent-' + (accent || 'blue') }, [
    el('div', { class: 'stat-value', text: String(value) }),
    el('div', { class: 'stat-label', text: label }),
    el('div', { class: 'cell-sub', text: sub || '' }),
  ]);
}

export async function renderUpdates(main) {
  let report = null;
  let filterMode = 'updates'; // 'updates' | 'held' | 'all'

  async function load(method = 'GET', path = '/api/admin/updates/status') {
    clear(main);
    main.appendChild(loadingEl('Checking application and dependency versions…'));
    try {
      report = await apiJson(method, path);
      draw();
    } catch (err) {
      clear(main);
      const retryBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Retry' });
      retryBtn.addEventListener('click', () => load('GET', '/api/admin/updates/status'));
      main.appendChild(
        el('div', { class: 'msg msg-error msg-row', role: 'alert' }, [
          el('span', { text: 'Failed to load update status: ' + err.message }),
          retryBtn,
        ])
      );
    }
  }

  function draw() {
    clear(main);
    const rel = (report && report.release) || {};
    const lock = (report && report.lock_sync) || {};
    const summary = (report && report.summary) || {};
    const packages = (report && report.packages) || [];
    const commands = (report && report.commands) || {};

    const checkBtn = el('button', {
      class: 'btn btn-primary',
      id: 'updates-check-btn',
      type: 'button',
    }, withIcon('🔄', 'Check for Updates'));
    checkBtn.addEventListener('click', async () => {
      checkBtn.disabled = true;
      checkBtn.textContent = 'Checking…';
      try {
        report = await apiJson('POST', '/api/admin/updates/check');
        toast('Update check completed', 'success');
        draw();
      } catch (err) {
        toast(err.message || 'Update check failed', 'error');
        checkBtn.disabled = false;
        checkBtn.replaceChildren(...withIcon('🔄', 'Check for Updates'));
      }
    });

    main.appendChild(
      el('div', { class: 'page-header page-header-row' }, [
        el('div', {}, [
          el('h2', { text: 'System & Package Updates' }),
          el('p', {
            class: 'page-desc',
            text: report && report.checked_at
              ? 'Last checked ' + fmtTime(report.checked_at)
              : 'Monitor snflwr.ai releases, lockfile integrity, and dependency updates',
          }),
        ]),
        el('div', { class: 'header-actions' }, [checkBtn]),
      ])
    );

    if (report && report.offline) {
      main.appendChild(
        el('div', {
          class: 'msg msg-warning',
          text: 'Showing only what is installed here. Nothing was looked up on the internet.',
        })
      );
    }

    main.appendChild(updateCheckCard());

    const relValue = rel.current_version ? 'v' + rel.current_version : '—';
    const relSub = rel.update_available && rel.latest_version
      ? 'Update available: v' + rel.latest_version
      : rel.error
        ? 'Release check offline'
        : 'Up to date';

    const lockValue = lock.in_sync ? 'In Sync' : 'Drifted';
    const lockSub = `${lock.pinned_count || 0} pins / ${lock.locked_count || 0} locked`;

    main.appendChild(
      el('div', { class: 'stat-grid', id: 'updates-summary-grid' }, [
        statCard('App Version', relValue, relSub, rel.update_available ? 'amber' : 'blue'),
        statCard('requirements.lock', lockValue, lockSub, lock.in_sync ? 'emerald' : 'red'),
        statCard('Safe Updates', summary.safe_updates_available || 0, 'Patch & minor available', 'violet'),
        statCard('Held Majors', summary.major_updates_held || 0, 'Compatibility holds', 'amber'),
      ])
    );

    // Safe Upgrade Commands card
    const cmdRows = [
      { label: 'Apply safe Python + website package updates (with lockfile & rollback)', cmd: commands.apply || 'python scripts/update_packages.py --apply --verify' },
      { label: 'Guarded Open WebUI container upgrade (snapshot + smoke + auto-rollback)', cmd: commands.owui || 'scripts/guarded_upgrade.sh owui' },
      { label: 'Guarded Ollama engine upgrade (snapshot + smoke + auto-rollback)', cmd: commands.ollama || 'scripts/guarded_upgrade.sh ollama' },
    ];
    const cmdList = el('div', { class: 'card-body cmd-list' });
    cmdRows.forEach(({ label, cmd }) => {
      const copyBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Copy', 'aria-label': 'Copy command: ' + label });
      copyBtn.addEventListener('click', () => copyText(cmd, 'Command'));
      cmdList.appendChild(
        el('div', { class: 'cmd-row' }, [
          el('div', { class: 'cmd-row-info' }, [
            el('div', { class: 'cell-sub', text: label }),
            el('code', { class: 'cmd-code', text: cmd }),
          ]),
          copyBtn,
        ])
      );
    });
    main.appendChild(
      el('div', { class: 'card' }, [
        el('div', { class: 'card-header' }, [el('h3', { text: 'Safe Upgrade Commands' })]),
        cmdList,
      ])
    );

    // Filter controls
    const filterBar = el('div', { class: 'header-actions filter-bar', role: 'group', 'aria-label': 'Which packages' });
    [
      { id: 'updates', label: `Safe Updates (${summary.safe_updates_available || 0})` },
      { id: 'held', label: `Held Majors (${summary.major_updates_held || 0})` },
      { id: 'all', label: `All Checked (${packages.length})` },
    ].forEach(({ id, label }) => {
      const btn = el('button', {
        class: 'btn btn-sm ' + (filterMode === id ? 'btn-primary' : 'btn-outline'),
        type: 'button',
        text: label,
        'aria-pressed': String(filterMode === id),
      });
      btn.addEventListener('click', () => {
        filterMode = id;
        draw();
      });
      filterBar.appendChild(btn);
    });

    const filtered = packages.filter((p) => {
      if (filterMode === 'updates') return Boolean(p.has_safe_update);
      if (filterMode === 'held') return Boolean(p.held_reason && p.latest !== p.target);
      return true;
    });

    const tableHost = el('div', { class: 'card-body compact' });
    if (filtered.length === 0) {
      tableHost.appendChild(
        emptyStateEl(
          '✅',
          filterMode === 'updates'
            ? 'All monitored packages are up to date within their safe major versions.'
            : 'No packages match this filter.'
        )
      );
    } else {
      const tbody = el('tbody');
      filtered.forEach((p) => {
        const badgeCls = p.has_safe_update
          ? (p.bump === 'major' ? 'badge-major' : 'badge-active')
          : 'badge-inactive';
        const statusText = p.has_safe_update ? p.bump : (p.held_reason ? 'held' : 'current');
        tbody.appendChild(
          el('tr', {}, [
            el('td', { class: 'cell-mono cell-manifest', text: p.manifest }),
            el('td', { class: 'cell-name', text: p.name }),
            el('td', { class: 'cell-mono', text: p.current }),
            el('td', { class: 'cell-mono', text: p.target }),
            el('td', { class: 'cell-mono', text: p.latest }),
            el('td', {}, [el('span', { class: 'badge ' + badgeCls, text: statusText })]),
            el('td', { class: 'cell-sub', text: p.held_reason || '—' }),
          ])
        );
      });

      tableHost.appendChild(
        tableArea('Packages',
          el('table', { id: 'updates-table' }, [
            el('thead', {}, [
              el('tr', {}, [
                el('th', { text: 'Manifest' }),
                el('th', { text: 'Package' }),
                el('th', { text: 'Current' }),
                el('th', { text: 'Safe Target' }),
                el('th', { text: 'Latest' }),
                el('th', { text: 'Status' }),
                el('th', { text: 'Notes' }),
              ]),
            ]),
            tbody,
          ])
        )
      );
    }

    main.appendChild(
      el('div', { class: 'card' }, [
        el('div', { class: 'card-header' }, [
          el('h3', { text: 'Dependency Inventory' }),
          filterBar,
        ]),
        tableHost,
      ])
    );
  }

  await load();
}
