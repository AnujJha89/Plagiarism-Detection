/**
 * Lazy-loaded Academic Rewrite & AI Detection Micro-Module.
 * Uses debounced word counting and throttled API triggers.
 */
import { apiRequest, debounce, throttle } from '../core/apiClient.js';
import { appState } from '../core/store.js';
import { showToast } from '../core/ui.js';

let initialized = false;

export function initParaphraserApp({ ensureAuthenticated, refreshQuota, refreshHealth }) {
    if (initialized) return;
    initialized = true;

    const inputEl = document.getElementById('para-input-text');
    const outputEl = document.getElementById('para-output-render');
    const toneEl = document.getElementById('para-tone');
    const btnRewrite = document.getElementById('btn-run-paraphrase');
    const btnDetectAi = document.getElementById('btn-detect-ai');
    const btnCopy = document.getElementById('btn-copy-paraphrase');
    const origWordsEl = document.getElementById('para-orig-words');
    const newWordsEl = document.getElementById('para-new-words');

    const updateWordCount = debounce(() => {
        const text = inputEl.value.trim();
        origWordsEl.textContent = text ? String(text.split(/\s+/).length) : '0';
    }, 120);

    inputEl.addEventListener('input', updateWordCount);

    btnRewrite.addEventListener('click', throttle(async () => {
        const text = inputEl.value.trim();
        if (!text) {
            showToast('Enter text to rewrite.', 'error');
            return;
        }
        const ok = await ensureAuthenticated();
        if (!ok) return;

        btnRewrite.disabled = true;
        btnCopy.disabled = true;
        btnRewrite.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Rewriting...';
        outputEl.textContent = 'Generating academic rewrite...';
        appState.isParaphrasing = true;
        refreshHealth(true);

        try {
            const data = await apiRequest('/api/v1/rewrite', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text, tone: toneEl.value }),
            });
            outputEl.textContent = data.rewritten_text;
            newWordsEl.textContent = String(data.rewritten_text.trim().split(/\s+/).length);
            btnCopy.disabled = false;
            refreshQuota();
            showToast('Text rewritten successfully.', 'success');
        } catch (err) {
            outputEl.textContent = `Error: ${err.message}`;
            showToast(err.message, 'error');
        } finally {
            btnRewrite.disabled = false;
            btnRewrite.innerHTML = '<i class="fa-solid fa-pen-nib"></i> Paraphrase';
            appState.isParaphrasing = false;
            refreshHealth(true);
        }
    }, 1200));

    btnDetectAi.addEventListener('click', throttle(async () => {
        const text = inputEl.value.trim();
        if (!text) {
            showToast('Enter text to analyze for AI signals.', 'error');
            return;
        }
        const ok = await ensureAuthenticated();
        if (!ok) return;

        btnDetectAi.disabled = true;
        try {
            const res = await apiRequest('/api/v1/detect_ai', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text }),
            });
            outputEl.textContent = `Verdict: ${res.verdict}\nEstimated AI Signal: ${res.ai_probability}%`;
            newWordsEl.textContent = '-';
            refreshQuota();
            showToast(`AI Check: ${res.verdict} (${res.ai_probability}%)`, 'info');
        } catch (err) {
            showToast(err.message, 'error');
        } finally {
            btnDetectAi.disabled = false;
        }
    }, 1000));

    btnCopy.addEventListener('click', () => {
        const content = outputEl.textContent;
        if (!content) return;
        navigator.clipboard.writeText(content)
            .then(() => showToast('Copied to clipboard.', 'success'))
            .catch(() => showToast('Copy failed.', 'error'));
    });
}
