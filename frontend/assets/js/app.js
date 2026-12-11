/**
 * Lemma Micro-Frontend Orchestrator Shell.
 * Handles auth session, client-side staleTime query caching, debounced search,
 * throttled health checks, and lazy dynamic import() of workspace micro-apps.
 */
import { apiRequest, debounce, throttle } from './modules/core/apiClient.js';
import { createCallbackRegistry } from './modules/core/memo.js';
import { animateViewEnter } from './modules/core/motion.js';
import { appState, queryClient } from './modules/core/store.js';
import { showToast } from './modules/core/ui.js';

document.addEventListener('DOMContentLoaded', () => {
    const callbacks = createCallbackRegistry();

    const views = {
        'nav-dashboard': document.getElementById('dashboard-home-view'),
        'nav-plagiarism': document.getElementById('dashboard-workspace'),
        'nav-aichat': document.getElementById('paraphraser-workspace'),
        'nav-export': document.getElementById('reports-workspace'),
        'nav-admin': document.getElementById('admin-workspace'),
    };

    const navItems = document.querySelectorAll('.nav-item');
    const profileAvatar = document.getElementById('profile-avatar');
    const profileName = document.getElementById('profile-name');
    const adminNavSection = document.getElementById('admin-nav-section');
    const adminNavList = document.getElementById('admin-nav-list');
    const quotaText = document.getElementById('quota-text');
    const quotaFill = document.getElementById('quota-fill');

    let plagiarismController = null;
    let reportsController = null;

    function updateAuthUI() {
        const user = appState.user;
        if (user) {
            profileName.textContent = user.name;
            profileAvatar.textContent = (user.name || 'R').charAt(0).toUpperCase();
            const isAdmin = user.role === 'admin';
            adminNavSection?.classList.toggle('hidden', !isAdmin);
            adminNavList?.classList.toggle('hidden', !isAdmin);
        } else {
            profileName.textContent = 'Sign In';
            profileAvatar.textContent = '?';
            adminNavSection?.classList.add('hidden');
            adminNavList?.classList.add('hidden');
        }
    }

    appState.subscribe(updateAuthUI);

    async function ensureAuthenticated() {
        if (appState.user) return true;
        const { openAuthModal } = await import('./modules/micro/authModal.js');
        return new Promise((resolve) => {
            openAuthModal({
                onAuthenticated: () => {
                    refreshQuota(true);
                    resolve(true);
                },
            });
        });
    }

    const refreshQuota = throttle(async (force = false) => {
        if (!appState.user) {
            if (quotaText) quotaText.textContent = '$0.00 / $1.00';
            if (quotaFill) quotaFill.style.width = '0%';
            return;
        }
        try {
            const usage = await queryClient.fetchQuery(
                `usage:${appState.user.id}`,
                () => apiRequest('/api/v1/usage'),
                { staleTime: 20000, force }
            );
            const pct = Math.min(100, Math.round((usage.user_daily_usd / Math.max(0.01, usage.user_daily_cap_usd)) * 100));
            if (quotaText) quotaText.textContent = `$${usage.user_daily_usd.toFixed(3)} / $${usage.user_daily_cap_usd.toFixed(2)}`;
            if (quotaFill) quotaFill.style.width = `${pct}%`;
        } catch (_) {}
    }, 2000);

    const refreshHealth = throttle(async (force = false) => {
        const hOllama = document.getElementById('health-ollama');
        const hOllamaText = document.getElementById('health-ollama-text');
        const hEs = document.getElementById('health-es');
        const hEsText = document.getElementById('health-es-text');
        const hDb = document.getElementById('health-db');
        const hDbText = document.getElementById('health-db-text');
        const hCelery = document.getElementById('health-celery');
        const hCeleryText = document.getElementById('health-celery-text');

        if (!hOllama || !hEs || !hDb || !hCelery) return;

        if (appState.isAnalyzing || appState.isParaphrasing) {
            if (appState.isAnalyzing) {
                hDb.className = 'health-item working-orange'; hDbText.textContent = 'Working';
                hEs.className = 'health-item working-orange'; hEsText.textContent = 'Working';
                hCelery.className = 'health-item working-orange'; hCeleryText.textContent = 'Working';
            }
            if (appState.isParaphrasing) {
                hOllama.className = 'health-item working-orange'; hOllamaText.textContent = 'Working';
            }
            return;
        }

        try {
            const health = await queryClient.fetchQuery(
                'health',
                () => apiRequest('/api/v1/health'),
                { staleTime: 15000, force }
            );
            const s = health.services || {};
            hOllama.className = s.ollama?.status === 'running' ? 'health-item online-green' : 'health-item offline-red';
            hOllamaText.textContent = s.ollama?.status === 'running' ? 'Running' : 'Offline';

            hEs.className = s.elasticsearch?.status === 'healthy' ? 'health-item healthy-green' : 'health-item offline-red';
            hEsText.textContent = s.elasticsearch?.status === 'healthy' ? 'Healthy' : 'Offline';

            hDb.className = s.database?.status === 'connected' ? 'health-item connected-green' : 'health-item offline-red';
            hDbText.textContent = s.database?.status === 'connected' ? 'Connected' : 'Offline';

            hCelery.className = s.celery?.status === 'idle' ? 'health-item idle-green' : 'health-item offline-red';
            hCeleryText.textContent = s.celery?.status === 'idle' ? 'Idle' : 'Offline';
        } catch (_) {
            hOllama.className = 'health-item offline-red'; hOllamaText.textContent = 'Offline';
            hEs.className = 'health-item offline-red'; hEsText.textContent = 'Offline';
            hDb.className = 'health-item offline-red'; hDbText.textContent = 'Offline';
            hCelery.className = 'health-item offline-red'; hCeleryText.textContent = 'Offline';
        }
    }, 3000);

    async function switchWorkspace(navId, searchQuery = '') {
        navItems.forEach((n) => n.classList.remove('active'));
        document.getElementById(navId)?.classList.add('active');

        Object.values(views).forEach((el) => el?.classList.add('hidden'));
        const targetView = views[navId];
        if (targetView) {
            targetView.classList.remove('hidden');
            animateViewEnter(targetView);
        }

        // Lazy-load micro-frontends on first navigation
        if (navId === 'nav-plagiarism') {
            const mod = await import('./modules/micro/plagiarismApp.js');
            plagiarismController = mod.initPlagiarismApp({
                ensureAuthenticated,
                refreshQuota,
                refreshHealth,
            });
        } else if (navId === 'nav-aichat') {
            const mod = await import('./modules/micro/paraphraserApp.js');
            mod.initParaphraserApp({
                ensureAuthenticated,
                refreshQuota,
                refreshHealth,
            });
        } else if (navId === 'nav-export') {
            const mod = await import('./modules/micro/reportsApp.js');
            reportsController = mod.initReportsApp({
                ensureAuthenticated,
                openReportInViewer: async (reportData, jobId) => {
                    await switchWorkspace('nav-plagiarism');
                    plagiarismController?.restoreReport(reportData, jobId);
                },
            });
            reportsController.load(searchQuery);
        } else if (navId === 'nav-admin') {
            const mod = await import('./modules/micro/adminApp.js');
            await mod.loadAdminPanel();
        }
    }

    navItems.forEach((item) => {
        item.addEventListener('click', callbacks.useCallback(`nav:${item.id}`, () => (e) => {
            e.preventDefault();
            switchWorkspace(item.id);
        }));
    });

    // Global Search (debounced -> opens cursor-paginated reports search)
    const searchInput = document.getElementById('global-search-input');
    if (searchInput) {
        const handleSearch = debounce((q) => {
            switchWorkspace('nav-export', q);
        }, 350);
        searchInput.addEventListener('input', (e) => {
            const val = e.target.value.trim();
            if (val.length >= 2 || val.length === 0) {
                handleSearch(val);
            }
        });
    }

    document.addEventListener('keydown', (e) => {
        if ((e.ctrlKey && e.key.toLowerCase() === 'k') || (e.ctrlKey && e.key === '/')) {
            e.preventDefault();
            searchInput?.focus();
            searchInput?.select();
        }
    });

    // Quick buttons
    document.getElementById('btn-quick-new')?.addEventListener('click', () => switchWorkspace('nav-plagiarism'));
    document.getElementById('btn-home-upload')?.addEventListener('click', () => switchWorkspace('nav-plagiarism'));
    document.getElementById('btn-home-reports')?.addEventListener('click', () => switchWorkspace('nav-export'));
    document.getElementById('btn-blank-new')?.addEventListener('click', () => switchWorkspace('nav-plagiarism'));

    const blankPrompt = document.getElementById('blank-prompt-input');
    blankPrompt?.addEventListener('keydown', async (e) => {
        if (e.key === 'Enter' && blankPrompt.value.trim()) {
            const text = blankPrompt.value.trim();
            blankPrompt.value = '';
            await switchWorkspace('nav-aichat');
            const paraInput = document.getElementById('para-input-text');
            if (paraInput) {
                paraInput.value = text;
                paraInput.dispatchEvent(new Event('input'));
            }
        }
    });

    // Auth Modal trigger
    document.getElementById('btn-auth-trigger')?.addEventListener('click', async () => {
        const { openAuthModal } = await import('./modules/micro/authModal.js');
        openAuthModal({ onAuthenticated: () => refreshQuota(true) });
    });

    // Theme switcher
    const themeBtn = document.getElementById('theme-toggle-btn');
    if (themeBtn) {
        const sunIcon = themeBtn.querySelector('.sun-icon');
        const moonIcon = themeBtn.querySelector('.moon-icon');
        const syncThemeIcons = (theme) => {
            sunIcon?.classList.toggle('hidden', theme === 'light');
            moonIcon?.classList.toggle('hidden', theme !== 'light');
        };
        syncThemeIcons(document.documentElement.getAttribute('data-theme') || 'light');
        themeBtn.addEventListener('click', () => {
            const next = (document.documentElement.getAttribute('data-theme') || 'light') === 'dark' ? 'light' : 'dark';
            document.documentElement.setAttribute('data-theme', next);
            localStorage.setItem('lemma-theme', next);
            syncThemeIcons(next);
        });
    }

    // Sidebar toggle
    const menuToggleBtn = document.getElementById('menu-toggle-btn');
    const sidebarPanel = document.getElementById('sidebar-panel');
    if (menuToggleBtn && sidebarPanel) {
        let overlay = document.querySelector('.sidebar-overlay');
        if (!overlay) {
            overlay = document.createElement('div');
            overlay.className = 'sidebar-overlay';
            sidebarPanel.parentNode.appendChild(overlay);
        }
        menuToggleBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            if (window.innerWidth < 768) {
                sidebarPanel.classList.toggle('open');
                overlay.classList.toggle('active');
            } else {
                const appEl = document.querySelector('.app-container');
                appEl?.classList.toggle('collapsed');
                localStorage.setItem('lemma-sidebar-state', appEl?.classList.contains('collapsed') ? 'collapsed' : 'expanded');
            }
        });
        overlay.addEventListener('click', () => {
            sidebarPanel.classList.remove('open');
            overlay.classList.remove('active');
        });
    }

    // Bootstrap API base URL + session
    (async function bootstrap() {
        try {
            if (typeof APIConfigManager !== 'undefined') {
                appState.apiBaseUrl = await APIConfigManager.getApiBaseUrl();
            }
        } catch (_) {}

        try {
            const me = await apiRequest('/api/v1/auth/me');
            appState.user = me.user;
            appState.csrfToken = me.csrf_token;
            appState.notify();
            refreshQuota(true);
        } catch (_) {
            updateAuthUI();
        }

        refreshHealth(true);
        setInterval(() => refreshHealth(false), 15000);
    })();
});
