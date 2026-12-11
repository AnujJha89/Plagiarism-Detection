/**
 * XSS-safe DOM helpers, toast notifications, and skeleton loaders.
 */
import { animateToastIn, animateToastOut } from './motion.js';

export function escapeHtml(str) {
    return String(str ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}

export function showToast(message, type = 'info') {
    const container = document.getElementById('toast-container');
    if (!container) return;

    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;

    const icon = document.createElement('i');
    if (type === 'error') {
        icon.className = 'fa-solid fa-circle-exclamation';
    } else if (type === 'success') {
        icon.className = 'fa-solid fa-circle-check';
    } else {
        icon.className = 'fa-solid fa-circle-info';
    }

    const msgEl = document.createElement('div');
    msgEl.className = 'toast-message';
    msgEl.textContent = String(message);

    toast.appendChild(icon);
    toast.appendChild(msgEl);
    container.appendChild(toast);
    animateToastIn(toast);

    setTimeout(() => {
        animateToastOut(toast, () => toast.remove());
    }, 3800);
}

export function renderSkeleton(container, lines = 4) {
    if (!container) return;
    container.innerHTML = '';
    for (let i = 0; i < lines; i++) {
        const line = document.createElement('div');
        line.className = 'skeleton-line';
        line.style.width = i === lines - 1 ? '65%' : '100%';
        container.appendChild(line);
    }
}
