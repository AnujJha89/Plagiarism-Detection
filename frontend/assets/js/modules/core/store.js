/**
 * Client-side Query Cache & State Store (React Query / TanStack-inspired).
 * Supports staleTime, in-flight request deduplication, and prefix invalidation.
 */

export class QueryClient {
    constructor() {
        this.cache = new Map();
        this.inFlight = new Map();
    }

    async fetchQuery(key, fetcher, { staleTime = 15000, force = false } = {}) {
        const now = Date.now();
        const entry = this.cache.get(key);

        if (!force && entry && now - entry.updatedAt < staleTime) {
            return entry.data;
        }

        if (this.inFlight.has(key)) {
            return this.inFlight.get(key);
        }

        const promise = (async () => {
            try {
                const data = await fetcher();
                this.cache.set(key, { data, updatedAt: Date.now() });
                return data;
            } finally {
                this.inFlight.delete(key);
            }
        })();

        this.inFlight.set(key, promise);
        return promise;
    }

    invalidate(prefix = '') {
        if (!prefix) {
            this.cache.clear();
            return;
        }
        for (const key of this.cache.keys()) {
            if (key.startsWith(prefix)) {
                this.cache.delete(key);
            }
        }
    }
}

export const queryClient = new QueryClient();

export const appState = {
    apiBaseUrl: '',
    user: null,
    csrfToken: null,
    activeView: 'dashboard-home-view',
    activeFile: null,
    uploadResponseData: null,
    currentJobId: null,
    isAnalyzing: false,
    isParaphrasing: false,
    listeners: new Set(),

    subscribe(listener) {
        this.listeners.add(listener);
        return () => this.listeners.delete(listener);
    },

    notify() {
        for (const fn of this.listeners) {
            fn(this);
        }
    },
};
