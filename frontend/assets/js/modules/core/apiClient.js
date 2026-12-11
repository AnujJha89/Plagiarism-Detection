/**
 * Hardened API client with cookie credentials, CSRF double-submit header,
 * debounce, throttle, and authenticated blob download.
 */
import { appState } from './store.js';

export function getCookieValue(name) {
    const cookies = document.cookie ? document.cookie.split('; ') : [];
    for (const part of cookies) {
        const idx = part.indexOf('=');
        if (idx === -1) continue;
        const k = decodeURIComponent(part.slice(0, idx));
        if (k === name) {
            return decodeURIComponent(part.slice(idx + 1));
        }
    }
    return null;
}

export function debounce(fn, waitMs = 300) {
    let timer = null;
    return function debounced(...args) {
        if (timer) clearTimeout(timer);
        timer = setTimeout(() => {
            timer = null;
            fn.apply(this, args);
        }, waitMs);
    };
}

export function throttle(fn, limitMs = 1000) {
    let lastRun = 0;
    let pending = null;
    return function throttled(...args) {
        const now = Date.now();
        const remaining = limitMs - (now - lastRun);
        if (remaining <= 0) {
            lastRun = now;
            return fn.apply(this, args);
        }
        if (!pending) {
            pending = setTimeout(() => {
                pending = null;
                lastRun = Date.now();
                fn.apply(this, args);
            }, remaining);
        }
    };
}

export async function apiRequest(path, options = {}) {
    const base = appState.apiBaseUrl || '';
    const url = path.startsWith('http') ? path : `${base}${path}`;
    const method = (options.method || 'GET').toUpperCase();

    const headers = new Headers(options.headers || {});
    if (method !== 'GET' && method !== 'HEAD' && method !== 'OPTIONS') {
        const csrf = getCookieValue('lemma_csrf_token') || appState.csrfToken;
        if (csrf) {
            headers.set('X-CSRF-Token', csrf);
        }
    }

    const fetchOptions = {
        ...options,
        method,
        headers,
        credentials: 'include',
    };

    const response = await fetch(url, fetchOptions);
    const contentType = response.headers.get('content-type') || '';

    if (!response.ok) {
        let message = `Request failed (${response.status})`;
        if (contentType.includes('application/json')) {
            const errData = await response.json().catch(() => null);
            if (errData && errData.detail) {
                message = typeof errData.detail === 'string'
                    ? errData.detail
                    : JSON.stringify(errData.detail);
            }
        }
        const err = new Error(message);
        err.status = response.status;
        throw err;
    }

    if (contentType.includes('application/json')) {
        return response.json();
    }
    return response;
}

export async function downloadAuthenticatedBlob(path, fallbackFilename = 'lemma_report.pdf') {
    const base = appState.apiBaseUrl || '';
    const url = path.startsWith('http') ? path : `${base}${path}`;
    const response = await fetch(url, { credentials: 'include' });
    if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        throw new Error(err.detail || `Download failed (${response.status})`);
    }
    const blob = await response.blob();
    const blobUrl = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = blobUrl;
    link.download = fallbackFilename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
}
