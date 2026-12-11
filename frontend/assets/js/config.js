/**
 * Lemma Central API Configuration Engine
 */
const APIConfigManager = {
    DEFAULT_DEV_URL: 'http://localhost:8000',
    STORAGE_KEY: 'lemma_override_api_url',

    async getApiBaseUrl() {
        const localOverride = localStorage.getItem(this.STORAGE_KEY);
        if (localOverride) {
            return localOverride;
        }

        // Same-origin deployment (served by FastAPI StaticFiles) preserves HttpOnly cookies & strict CSP
        if (window.location.protocol === 'http:' || window.location.protocol === 'https:') {
            return window.location.origin;
        }

        return this.DEFAULT_DEV_URL;
    },

    setDeveloperOverrideUrl(url) {
        if (!url) {
            localStorage.removeItem(this.STORAGE_KEY);
            return;
        }
        localStorage.setItem(this.STORAGE_KEY, url);
    },
};
