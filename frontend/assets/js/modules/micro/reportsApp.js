/**
 * Lazy-loaded Cursor-Paginated Reports History Micro-Module.
 * Caches pages via QueryClient (staleTime: 20s) and supports debounced search.
 */
import { apiRequest, downloadAuthenticatedBlob } from '../core/apiClient.js';
import { appState, queryClient } from '../core/store.js';
import { escapeHtml, renderSkeleton, showToast } from '../core/ui.js';

let initialized = false;
let currentCursor = null;
let loadedItems = [];
let currentQuery = '';

export function initReportsApp({ ensureAuthenticated, openReportInViewer }) {
    const table = document.getElementById('reports-table');
    const tbody = document.getElementById('reports-table-body');
    const emptyState = document.getElementById('reports-empty-state');
    const skeletonEl = document.getElementById('reports-skeleton');
    const paginationFooter = document.getElementById('reports-pagination-footer');
    const btnLoadMore = document.getElementById('btn-load-more-reports');
    const btnRefresh = document.getElementById('btn-refresh-reports');

    function renderRows() {
        tbody.innerHTML = '';
        if (loadedItems.length === 0) {
            table.classList.add('hidden');
            emptyState.classList.remove('hidden');
            paginationFooter.classList.add('hidden');
            return;
        }

        table.classList.remove('hidden');
        emptyState.classList.add('hidden');

        loadedItems.forEach((item) => {
            const tr = document.createElement('tr');
            const pct = Math.round((item.plagiarism_score || 0) * 100);
            const badgeCls = pct > 50 ? 'badge-red' : pct > 20 ? 'badge-orange' : 'badge-green';

            tr.innerHTML = `
                <td><strong>${escapeHtml(item.filename)}</strong></td>
                <td>${escapeHtml(new Date(item.created_at).toLocaleString())}</td>
                <td><span class="badge ${badgeCls}">${pct}% Similarity</span></td>
                <td><span class="badge badge-dim">${escapeHtml(item.status)}</span></td>
                <td style="text-align: right;">
                    <button class="btn btn-sm btn-outline btn-view-report" data-jobid="${escapeHtml(item.id)}" style="margin-right: 0.35rem;">View</button>
                    <button class="btn btn-sm btn-secondary btn-pdf-report" data-jobid="${escapeHtml(item.id)}" data-name="${escapeHtml(item.filename)}">PDF</button>
                </td>
            `;
            tbody.appendChild(tr);
        });

        tbody.querySelectorAll('.btn-view-report').forEach((btn) => {
            btn.addEventListener('click', async () => {
                try {
                    const data = await apiRequest(`/api/v1/status/${btn.dataset.jobid}`);
                    if (data.result) {
                        openReportInViewer(data.result, btn.dataset.jobid);
                    } else {
                        showToast('Report result is not ready yet.', 'info');
                    }
                } catch (err) {
                    showToast(err.message, 'error');
                }
            });
        });

        tbody.querySelectorAll('.btn-pdf-report').forEach((btn) => {
            btn.addEventListener('click', async () => {
                try {
                    const outName = (btn.dataset.name || 'lemma').replace(/\.[^.]+$/, '') + '_report.pdf';
                    await downloadAuthenticatedBlob(`/api/v1/documents/report/${btn.dataset.jobid}`, outName);
                } catch (err) {
                    showToast(err.message, 'error');
                }
            });
        });

        paginationFooter.classList.toggle('hidden', !currentCursor);
    }

    async function fetchPage({ reset = false, force = false, searchQuery = currentQuery } = {}) {
        const ok = await ensureAuthenticated();
        if (!ok) {
            loadedItems = [];
            currentCursor = null;
            renderRows();
            return;
        }

        if (reset) {
            currentCursor = null;
            loadedItems = [];
            currentQuery = searchQuery || '';
            skeletonEl.classList.remove('hidden');
            renderSkeleton(skeletonEl, 4);
            table.classList.add('hidden');
            emptyState.classList.add('hidden');
        }

        const params = new URLSearchParams({ limit: '10' });
        if (currentCursor) params.set('cursor', currentCursor);
        if (currentQuery) params.set('q', currentQuery);

        const cacheKey = `reports:${appState.user?.id || 'anon'}:${params.toString()}`;
        try {
            const page = await queryClient.fetchQuery(
                cacheKey,
                () => apiRequest(`/api/v1/reports?${params.toString()}`),
                { staleTime: 20000, force }
            );
            loadedItems = reset ? page.items : [...loadedItems, ...page.items];
            currentCursor = page.next_cursor;
            renderRows();
        } catch (err) {
            showToast(err.message, 'error');
        } finally {
            skeletonEl.classList.add('hidden');
        }
    }

    if (!initialized) {
        initialized = true;
        btnLoadMore.addEventListener('click', () => fetchPage({ reset: false }));
        btnRefresh.addEventListener('click', () => {
            queryClient.invalidate('reports:');
            fetchPage({ reset: true, force: true });
        });
    }

    return {
        load: (searchQuery = '') => fetchPage({ reset: true, searchQuery }),
    };
}
