/**
 * Lazy-loaded Admin Security, DB Rules & Spend Cap Micro-Module.
 * Only fetched and rendered for users with role === 'admin'.
 */
import { apiRequest } from '../core/apiClient.js';
import { queryClient } from '../core/store.js';
import { escapeHtml, renderSkeleton, showToast } from '../core/ui.js';

export async function loadAdminPanel() {
    const container = document.getElementById('admin-panel-content');
    if (!container) return;

    renderSkeleton(container, 6);

    try {
        const [stats, prodCheck, logs] = await Promise.all([
            queryClient.fetchQuery('admin:stats', () => apiRequest('/api/v1/admin/stats'), { staleTime: 10000 }),
            queryClient.fetchQuery('admin:prod', () => apiRequest('/api/v1/admin/prod-check'), { staleTime: 30000 }),
            queryClient.fetchQuery('admin:logs', () => apiRequest('/api/v1/admin/audit-logs?limit=8'), { staleTime: 10000 }),
        ]);

        const db = stats.database;
        const spend = stats.spend;
        const cfg = stats.config_summary;

        const checksHtml = Object.entries(prodCheck.checks)
            .map(([k, v]) => `<li><span class="badge ${v ? 'badge-green' : 'badge-orange'}">${v ? 'PASS' : 'WARN'}</span> ${escapeHtml(k)}</li>`)
            .join('');

        const indexesHtml = (db.indexes || [])
            .map((idx) => `<span class="badge badge-dim" style="margin:2px;">${escapeHtml(idx)}</span>`)
            .join('');

        const logsHtml = (logs.items || [])
            .map((l) => `
                <tr>
                    <td>${escapeHtml(l.action)}</td>
                    <td>${escapeHtml(l.resource || '-')}</td>
                    <td>${escapeHtml(l.ip_address || '-')}</td>
                    <td>${escapeHtml(String(l.status_code ?? '-'))}</td>
                </tr>
            `)
            .join('');

        container.innerHTML = `
            <div class="panel-header-row">
                <div>
                    <h3>Admin Security &amp; Spend Console</h3>
                    <p style="font-size:0.84rem;color:var(--text-muted);">API keys masked &middot; RBAC enforced &middot; DB constraints active</p>
                </div>
                <button class="btn btn-sm btn-outline" id="btn-admin-refresh">Refresh</button>
            </div>

            <div class="admin-grid">
                <div class="admin-stat-card">
                    <h4>Spend Caps</h4>
                    <p style="font-size:0.85rem;margin-top:0.5rem;">Global Daily: <strong>$${spend.global_daily_usd}</strong> / $${spend.daily_cap_usd}</p>
                    <p style="font-size:0.85rem;">Global Monthly: <strong>$${spend.global_monthly_usd}</strong> / $${spend.monthly_cap_usd}</p>
                    <p style="font-size:0.85rem;">Gemini Key: <strong>${escapeHtml(cfg.gemini_api_key)}</strong></p>
                </div>

                <div class="admin-stat-card">
                    <h4>Database Rules &amp; Indexes</h4>
                    <p style="font-size:0.85rem;margin-top:0.5rem;">Engine: <strong>${escapeHtml(db.engine)}</strong></p>
                    <p style="font-size:0.85rem;">FK Enforced: <strong>${db.foreign_keys_enabled ? 'YES' : 'NO'}</strong> (${escapeHtml(db.journal_mode)})</p>
                    <div style="margin-top:0.5rem;">${indexesHtml}</div>
                </div>

                <div class="admin-stat-card">
                    <h4>Production Readiness (${escapeHtml(prodCheck.env)})</h4>
                    <ul class="admin-check-list">${checksHtml}</ul>
                </div>
            </div>

            <div class="reports-table-container" style="margin-top:1.5rem;">
                <h4 style="margin-bottom:0.5rem;">Recent Security Audit Logs</h4>
                <table class="reports-table">
                    <thead>
                        <tr><th>Action</th><th>Resource</th><th>IP</th><th>Status</th></tr>
                    </thead>
                    <tbody>${logsHtml || '<tr><td colspan="4">No audit events yet.</td></tr>'}</tbody>
                </table>
            </div>
        `;

        document.getElementById('btn-admin-refresh')?.addEventListener('click', () => {
            queryClient.invalidate('admin:');
            loadAdminPanel();
        });
    } catch (err) {
        container.innerHTML = `<p style="color:var(--status-bad);">${escapeHtml(err.message)}</p>`;
        showToast(err.message, 'error');
    }
}
