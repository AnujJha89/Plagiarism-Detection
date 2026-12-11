/**
 * Lazy-loaded Authentication & Session Modal Micro-Module.
 */
import { apiRequest } from '../core/apiClient.js';
import { animateModalIn } from '../core/motion.js';
import { appState, queryClient } from '../core/store.js';
import { escapeHtml, showToast } from '../core/ui.js';

export function openAuthModal({ onAuthenticated } = {}) {
    const root = document.getElementById('auth-modal-root');
    if (!root) return;

    if (appState.user) {
        root.innerHTML = `
            <div class="modal-backdrop" id="auth-backdrop">
                <div class="modal-card" id="auth-modal-card">
                    <div class="modal-header">
                        <h3>Session</h3>
                        <button class="modal-close" id="auth-close-btn" aria-label="Close">&times;</button>
                    </div>
                    <p style="font-size: 0.9rem; color: var(--text-secondary); margin-bottom: 1rem;">
                        Signed in as <strong>${escapeHtml(appState.user.name)}</strong> (${escapeHtml(appState.user.email)})
                        <span class="badge badge-rosewood" style="margin-left: 6px;">${escapeHtml(appState.user.role)}</span>
                    </p>
                    <button class="btn btn-primary btn-full" id="btn-logout-confirm">Sign Out</button>
                </div>
            </div>
        `;
        const card = document.getElementById('auth-modal-card');
        animateModalIn(card);

        const close = () => { root.innerHTML = ''; };
        document.getElementById('auth-close-btn').addEventListener('click', close);
        document.getElementById('auth-backdrop').addEventListener('click', (e) => {
            if (e.target.id === 'auth-backdrop') close();
        });
        document.getElementById('btn-logout-confirm').addEventListener('click', async () => {
            try {
                await apiRequest('/api/v1/auth/logout', { method: 'POST' });
            } catch (_) {}
            appState.user = null;
            appState.csrfToken = null;
            queryClient.invalidate();
            appState.notify();
            close();
            showToast('Signed out.', 'info');
        });
        return;
    }

    let mode = 'login';

    function renderForm() {
        const isRegister = mode === 'register';
        root.innerHTML = `
            <div class="modal-backdrop" id="auth-backdrop">
                <div class="modal-card" id="auth-modal-card">
                    <div class="modal-header">
                        <h3>${isRegister ? 'Create Account' : 'Sign In'}</h3>
                        <button class="modal-close" id="auth-close-btn" aria-label="Close">&times;</button>
                    </div>
                    <form id="auth-form">
                        ${isRegister ? `
                        <div class="form-field">
                            <label for="auth-name">Full Name</label>
                            <input type="text" id="auth-name" required minlength="2" maxlength="80" placeholder="Researcher Name" />
                        </div>` : ''}
                        <div class="form-field">
                            <label for="auth-email">Email</label>
                            <input type="email" id="auth-email" required maxlength="254" placeholder="you@university.edu" />
                        </div>
                        <div class="form-field">
                            <label for="auth-password">Password</label>
                            <input type="password" id="auth-password" required minlength="8" maxlength="128" placeholder="Minimum 8 characters" />
                        </div>
                        <button type="submit" class="btn btn-primary btn-full" id="auth-submit-btn">
                            ${isRegister ? 'Create Account' : 'Sign In'}
                        </button>
                    </form>
                    <p style="text-align: center; margin-top: 1rem; font-size: 0.84rem; color: var(--text-secondary);">
                        ${isRegister ? 'Already have an account?' : 'New to Lemma?'}
                        <button type="button" id="auth-switch-mode" style="background:none;border:none;color:var(--accent-primary);font-weight:700;cursor:pointer;margin-left:4px;">
                            ${isRegister ? 'Sign In' : 'Create Account'}
                        </button>
                    </p>
                </div>
            </div>
        `;

        const card = document.getElementById('auth-modal-card');
        animateModalIn(card);

        const close = () => { root.innerHTML = ''; };
        document.getElementById('auth-close-btn').addEventListener('click', close);
        document.getElementById('auth-backdrop').addEventListener('click', (e) => {
            if (e.target.id === 'auth-backdrop') close();
        });
        document.getElementById('auth-switch-mode').addEventListener('click', () => {
            mode = isRegister ? 'login' : 'register';
            renderForm();
        });

        document.getElementById('auth-form').addEventListener('submit', async (e) => {
            e.preventDefault();
            const submitBtn = document.getElementById('auth-submit-btn');
            submitBtn.disabled = true;
            try {
                const email = document.getElementById('auth-email').value.trim();
                const password = document.getElementById('auth-password').value;
                const payload = { email, password };
                if (isRegister) {
                    payload.name = document.getElementById('auth-name').value.trim();
                }

                const endpoint = isRegister ? '/api/v1/auth/register' : '/api/v1/auth/login';
                const data = await apiRequest(endpoint, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload),
                });

                appState.user = data.user;
                appState.csrfToken = data.csrf_token;
                queryClient.invalidate();
                appState.notify();
                close();
                showToast(`Welcome, ${data.user.name}!`, 'success');
                if (onAuthenticated) onAuthenticated(data.user);
            } catch (err) {
                showToast(err.message, 'error');
                submitBtn.disabled = false;
            }
        });
    }

    renderForm();
}
