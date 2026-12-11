/**
 * Memoization & stable callback cache helpers for frontend micro-modules.
 */

export function memoize(fn, keyResolver = (...args) => JSON.stringify(args), maxEntries = 100) {
    const cache = new Map();
    return function memoized(...args) {
        const key = keyResolver(...args);
        if (cache.has(key)) {
            return cache.get(key);
        }
        const value = fn(...args);
        if (cache.size >= maxEntries) {
            const oldestKey = cache.keys().next().value;
            cache.delete(oldestKey);
        }
        cache.set(key, value);
        return value;
    };
}

export function createCallbackRegistry() {
    const callbacks = new Map();
    return {
        useCallback(key, factory) {
            if (!callbacks.has(key)) {
                callbacks.set(key, factory());
            }
            return callbacks.get(key);
        },
        clear() {
            callbacks.clear();
        },
    };
}
