/**
 * Lazy-loaded Plagiarism Checker Micro-Module.
 * Uses memoized sentence highlight calculation and throttled API calls.
 */
import { apiRequest, downloadAuthenticatedBlob, throttle } from '../core/apiClient.js';
import { memoize } from '../core/memo.js';
import { animateCounter } from '../core/motion.js';
import { appState, queryClient } from '../core/store.js';
import { escapeHtml, showToast } from '../core/ui.js';

let initialized = false;

const computeBreakdown = memoize((analysis) => {
    const total = analysis.total_sentences || 0;
    const lexicalCount = analysis.lexical_matches_count || 0;
    const hybridCount = analysis.hybrid_matches_count || 0;
    const semanticCount = analysis.semantic_matches_count || 0;

    const pctL = total > 0 ? Math.round((lexicalCount / total) * 100) : 0;
    const pctH = total > 0 ? Math.round((hybridCount / total) * 100) : 0;
    const pctS = total > 0 ? Math.round((semanticCount / total) * 100) : 0;
    const pctO = Math.max(0, 100 - pctL - pctH - pctS);
    return { pctL, pctH, pctS, pctO, totalPlag: pctL + pctH + pctS };
}, (analysis) => `${analysis.total_sentences}-${analysis.lexical_matches_count}-${analysis.hybrid_matches_count}-${analysis.semantic_matches_count}`);

export function initPlagiarismApp({ ensureAuthenticated, refreshQuota, refreshHealth }) {
    if (initialized) return;
    initialized = true;

    const dropZone = document.getElementById('drop-zone');
    const fileInput = document.getElementById('file-input');
    const documentViewer = document.getElementById('document-viewer');
    const documentRender = document.getElementById('document-content-render');
    const viewerFilename = document.getElementById('viewer-filename');
    const viewerDocType = document.getElementById('viewer-doc-type');
    const btnReupload = document.getElementById('btn-reupload');
    const btnRunAnalysis = document.getElementById('btn-run-analysis');
    const btnDownloadPdf = document.getElementById('btn-download-pdf');

    const metaChars = document.getElementById('meta-chars');
    const metaSentences = document.getElementById('meta-sentences');
    const metaFilename = document.getElementById('meta-filename');
    const metaStatus = document.getElementById('meta-status');

    const inspectorPlaceholder = document.getElementById('inspector-placeholder');
    const inspectorData = document.getElementById('inspector-data');
    const inspectStart = document.getElementById('inspect-start');
    const inspectEnd = document.getElementById('inspect-end');
    const inspectText = document.getElementById('inspect-text');
    const btnQuickParaphrase = document.getElementById('btn-quick-paraphrase');

    function resetMetricsUI() {
        const lexicalChk = document.getElementById('chk-lexical');
        const semanticChk = document.getElementById('chk-semantic');
        const progressScore = document.getElementById('plagiarism-score-text');
        const progressCircle = document.querySelector('.circular-progress');

        if (progressScore) progressScore.textContent = '0%';
        if (progressCircle) {
            progressCircle.style.background = 'conic-gradient(var(--border-color) 360deg, transparent 0deg)';
        }
        document.getElementById('legend-val-lexical').textContent = '0%';
        document.getElementById('legend-val-hybrid').textContent = '0%';
        document.getElementById('legend-val-semantic').textContent = '0%';
        document.getElementById('legend-val-original').textContent = '100%';

        lexicalChk.innerHTML = '<i class="fa-regular fa-circle"></i> Lexical Matching (TF-IDF)';
        lexicalChk.className = 'checklist-item';
        semanticChk.innerHTML = '<i class="fa-regular fa-circle"></i> Semantic Indexing (FAISS)';
        semanticChk.className = 'checklist-item';
    }

    function setMetaBadge(label) {
        metaStatus.innerHTML = '';
        const span = document.createElement('span');
        span.className = 'badge badge-dim';
        span.textContent = label;
        metaStatus.appendChild(span);
    }

    function renderDocument(data) {
        viewerFilename.textContent = data.filename;
        viewerDocType.textContent = (data.filename.split('.').pop() || 'TXT').toUpperCase();
        metaChars.textContent = Number(data.char_count || 0).toLocaleString();
        metaSentences.textContent = Number(data.sentence_count || 0).toLocaleString();
        setMetaBadge('Segmented');

        documentRender.innerHTML = '';
        if (!data.sentences || data.sentences.length === 0) {
            documentRender.textContent = data.text || 'Empty document.';
            dropZone.classList.add('hidden');
            documentViewer.classList.remove('hidden');
            return;
        }

        const frag = document.createDocumentFragment();
        const fullText = data.text;
        let lastOffset = 0;

        data.sentences.forEach((sentence, index) => {
            const start = sentence.start_char;
            const end = sentence.end_char;
            if (start > lastOffset) {
                frag.appendChild(document.createTextNode(fullText.substring(lastOffset, start)));
            }

            const sentSpan = document.createElement('span');
            sentSpan.className = 'doc-sentence';
            sentSpan.textContent = sentence.text;
            sentSpan.dataset.index = String(index);
            sentSpan.dataset.start = String(start);
            sentSpan.dataset.end = String(end);

            sentSpan.addEventListener('mouseenter', () => {
                if (!document.querySelector('.doc-sentence.active')) {
                    const matchData = sentSpan.dataset.match ? JSON.parse(sentSpan.dataset.match) : null;
                    inspectSentence(sentence, matchData);
                }
            });

            sentSpan.addEventListener('click', (e) => {
                e.stopPropagation();
                document.querySelectorAll('.doc-sentence.active').forEach((s) => s.classList.remove('active'));
                sentSpan.classList.add('active');
                const matchData = sentSpan.dataset.match ? JSON.parse(sentSpan.dataset.match) : null;
                inspectSentence(sentence, matchData);
            });

            frag.appendChild(sentSpan);
            lastOffset = end;
        });

        if (lastOffset < fullText.length) {
            frag.appendChild(document.createTextNode(fullText.substring(lastOffset)));
        }

        documentRender.appendChild(frag);
        dropZone.classList.add('hidden');
        documentViewer.classList.remove('hidden');
    }

    function inspectSentence(sentence, matchData) {
        inspectorPlaceholder.classList.add('hidden');
        inspectorData.classList.remove('hidden');
        inspectStart.textContent = sentence.start_char;
        inspectEnd.textContent = sentence.end_char;
        inspectText.textContent = `"${sentence.text}"`;

        const paraphraseBlock = document.getElementById('paraphrase-result-block');
        if (paraphraseBlock) paraphraseBlock.classList.add('hidden');

        const matchDetailsDiv = document.getElementById('plagiarism-match-details');
        const inspectMatchRefText = document.getElementById('inspect-match-ref-text');
        const matchSourceBlock = inspectMatchRefText ? inspectMatchRefText.closest('.inspector-text-block') : null;

        if (matchData) {
            matchDetailsDiv.classList.remove('hidden');
            if (matchSourceBlock) matchSourceBlock.classList.remove('hidden');

            const matchTypeBadge = document.getElementById('inspect-match-type');
            const matchScoreBadge = document.getElementById('inspect-match-score');
            const matchTitle = document.getElementById('inspect-match-title');
            const matchCitation = document.getElementById('inspect-match-citation');

            const badgeMap = {
                lexical: ['badge-red', 'Lexical Match'],
                hybrid: ['badge-orange', 'Hybrid Match'],
                semantic: ['badge-rosewood', 'Semantic Match'],
            };
            const [cls, label] = badgeMap[matchData.match_type] || badgeMap.semantic;
            matchTypeBadge.className = `badge ${cls}`;
            matchTypeBadge.textContent = label;
            matchScoreBadge.className = `badge ${cls}`;
            matchScoreBadge.textContent = `${Math.round(matchData.score * 100)}% Similarity`;

            inspectMatchRefText.textContent = `"${matchData.matched_sentence.text}"`;
            matchTitle.textContent = matchData.matched_sentence.doc_title;
            matchCitation.textContent = `${matchData.matched_sentence.doc_author} — ${matchData.matched_sentence.doc_source}`;
        } else {
            matchDetailsDiv.classList.add('hidden');
        }
    }

    function applyPlagiarismHighlights(analysis) {
        if (!analysis || !analysis.matches) return;
        const matchesMap = new Map();
        analysis.matches.forEach((m) => matchesMap.set(m.query_sentence.start_char, m));

        document.querySelectorAll('.doc-sentence').forEach((span) => {
            const start = parseInt(span.dataset.start, 10);
            const match = matchesMap.get(start);
            span.className = 'doc-sentence';

            if (match) {
                const text = span.textContent;
                span.classList.add('plagiarized', `match-${match.match_type}`);
                span.dataset.match = JSON.stringify(match);

                const markClass = `mark-${match.match_type}`;
                const highlights = match.highlights || [];
                if (highlights.length > 0) {
                    const sorted = highlights
                        .map((hl) => ({ start: hl.start_char - start, end: hl.end_char - start }))
                        .sort((a, b) => a.start - b.start);
                    let html = '';
                    let lastIdx = 0;
                    sorted.forEach((hl) => {
                        if (hl.start > lastIdx) html += escapeHtml(text.substring(lastIdx, hl.start));
                        html += `<mark class="${markClass}">${escapeHtml(text.substring(hl.start, hl.end))}</mark>`;
                        lastIdx = hl.end;
                    });
                    if (lastIdx < text.length) html += escapeHtml(text.substring(lastIdx));
                    span.innerHTML = html;
                } else {
                    span.innerHTML = `<mark class="${markClass}">${escapeHtml(text)}</mark>`;
                }
            } else {
                span.classList.add('original');
                span.removeAttribute('data-match');
            }
        });
    }

    function renderAnalysisScore(analysis) {
        const { pctL, pctH, pctS, pctO, totalPlag } = computeBreakdown(analysis);
        const progressScore = document.getElementById('plagiarism-score-text');
        const progressCircle = document.querySelector('.circular-progress');

        animateCounter(progressScore, totalPlag, '%');
        const degL = pctL * 3.6;
        const degH = pctH * 3.6;
        const degS = pctS * 3.6;
        progressCircle.style.background = `conic-gradient(var(--status-bad) 0deg ${degL}deg, var(--status-warn) ${degL}deg ${degL + degH}deg, var(--accent-primary) ${degL + degH}deg ${degL + degH + degS}deg, var(--status-good) ${degL + degH + degS}deg 360deg)`;

        document.getElementById('legend-val-lexical').textContent = `${pctL}%`;
        document.getElementById('legend-val-hybrid').textContent = `${pctH}%`;
        document.getElementById('legend-val-semantic').textContent = `${pctS}%`;
        document.getElementById('legend-val-original').textContent = `${pctO}%`;
    }

    async function uploadDocument(file) {
        const ok = await ensureAuthenticated();
        if (!ok) return;

        metaFilename.textContent = file.name;
        setMetaBadge('Uploading...');
        showToast(`Uploading ${file.name}...`, 'info');

        const formData = new FormData();
        formData.append('file', file);

        try {
            const data = await apiRequest('/api/v1/documents/upload', {
                method: 'POST',
                body: formData,
            });
            appState.uploadResponseData = data;
            renderDocument(data);
            resetMetricsUI();
            btnRunAnalysis.disabled = false;
            btnDownloadPdf.classList.add('hidden');
            setMetaBadge('Uploaded');
            showToast('Document uploaded and verified.', 'success');
            refreshQuota();
        } catch (err) {
            showToast(err.message, 'error');
            metaFilename.textContent = 'No file uploaded';
            setMetaBadge('Idle');
            btnRunAnalysis.disabled = true;
        }
    }

    const triggerAnalysis = throttle(async () => {
        if (!appState.activeFile || !(appState.activeFile instanceof File)) {
            showToast('Please upload a document first.', 'error');
            return;
        }
        const ok = await ensureAuthenticated();
        if (!ok) return;

        const lexicalChk = document.getElementById('chk-lexical');
        const semanticChk = document.getElementById('chk-semantic');

        btnRunAnalysis.disabled = true;
        setMetaBadge('Queued...');
        lexicalChk.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Running Lexical Scan...';
        lexicalChk.className = 'checklist-item done';
        appState.isAnalyzing = true;
        refreshHealth(true);

        const formData = new FormData();
        formData.append('file', appState.activeFile);

        try {
            const data = await apiRequest('/api/v1/analyze', {
                method: 'POST',
                body: formData,
            });
            appState.currentJobId = data.job_id;
            pollStatus(data.job_id);
        } catch (err) {
            appState.isAnalyzing = false;
            refreshHealth(true);
            setMetaBadge('Failed');
            btnRunAnalysis.disabled = false;
            showToast(err.message, 'error');
        }
    }, 1500);

    function pollStatus(jobId) {
        const lexicalChk = document.getElementById('chk-lexical');
        const semanticChk = document.getElementById('chk-semantic');

        const timer = setInterval(async () => {
            try {
                const data = await apiRequest(`/api/v1/status/${jobId}`);
                if (data.status === 'completed') {
                    clearInterval(timer);
                    appState.isAnalyzing = false;
                    refreshHealth(true);

                    appState.uploadResponseData = data.result;
                    setMetaBadge('Analyzed');
                    lexicalChk.innerHTML = '<i class="fa-regular fa-circle-check"></i> Lexical Match Complete';
                    semanticChk.innerHTML = '<i class="fa-regular fa-circle-check"></i> Semantic Match Complete';
                    semanticChk.className = 'checklist-item done';

                    renderAnalysisScore(data.result.analysis);
                    applyPlagiarismHighlights(data.result.analysis);
                    btnDownloadPdf.classList.remove('hidden');
                    btnRunAnalysis.disabled = false;
                    queryClient.invalidate('reports:');
                    refreshQuota();
                    showToast('Analysis completed.', 'success');
                } else if (data.status === 'failed') {
                    clearInterval(timer);
                    appState.isAnalyzing = false;
                    refreshHealth(true);
                    setMetaBadge('Failed');
                    btnRunAnalysis.disabled = false;
                    showToast(data.error || 'Analysis failed.', 'error');
                } else if (data.status === 'processing') {
                    setMetaBadge('Analyzing...');
                    semanticChk.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Indexing Semantic Vectors...';
                    semanticChk.className = 'checklist-item done';
                }
            } catch (err) {
                clearInterval(timer);
                appState.isAnalyzing = false;
                refreshHealth(true);
                setMetaBadge('Failed');
                btnRunAnalysis.disabled = false;
                showToast(err.message, 'error');
            }
        }, 1200);
    }

    function handleFileSelection(file) {
        const allowed = ['txt', 'docx', 'pdf'];
        const ext = (file.name.split('.').pop() || '').toLowerCase();
        if (!allowed.includes(ext)) {
            showToast(`Unsupported file type: .${ext}`, 'error');
            return;
        }
        if (file.size > 25 * 1024 * 1024) {
            showToast('File size exceeds 25MB limit.', 'error');
            return;
        }
        appState.activeFile = file;
        uploadDocument(file);
    }

    dropZone.addEventListener('click', () => fileInput.click());
    fileInput.addEventListener('change', (e) => {
        if (e.target.files.length > 0) handleFileSelection(e.target.files[0]);
    });
    dropZone.addEventListener('dragover', (e) => {
        e.preventDefault();
        dropZone.classList.add('dragover');
    });
    dropZone.addEventListener('dragleave', () => dropZone.classList.remove('dragover'));
    dropZone.addEventListener('drop', (e) => {
        e.preventDefault();
        dropZone.classList.remove('dragover');
        if (e.dataTransfer.files.length > 0) handleFileSelection(e.dataTransfer.files[0]);
    });

    btnReupload.addEventListener('click', () => {
        documentViewer.classList.add('hidden');
        dropZone.classList.remove('hidden');
        fileInput.value = '';
        metaChars.textContent = '-';
        metaSentences.textContent = '-';
        metaFilename.textContent = 'No file uploaded';
        setMetaBadge('Idle');
        inspectorPlaceholder.classList.remove('hidden');
        inspectorData.classList.add('hidden');
        resetMetricsUI();
        appState.activeFile = null;
        appState.uploadResponseData = null;
        appState.currentJobId = null;
        btnDownloadPdf.classList.add('hidden');
        btnRunAnalysis.disabled = true;
    });

    btnRunAnalysis.addEventListener('click', triggerAnalysis);

    btnDownloadPdf.addEventListener('click', async () => {
        if (!appState.currentJobId) return;
        try {
            showToast('Preparing PDF report...', 'info');
            await downloadAuthenticatedBlob(
                `/api/v1/documents/report/${appState.currentJobId}`,
                `${(appState.uploadResponseData?.filename || 'lemma').replace(/\.[^.]+$/, '')}_report.pdf`
            );
        } catch (err) {
            showToast(err.message, 'error');
        }
    });

    btnQuickParaphrase.addEventListener('click', throttle(async () => {
        const sentenceText = inspectText.textContent.replace(/^"|"$/g, '').trim();
        if (!sentenceText) return;
        const ok = await ensureAuthenticated();
        if (!ok) return;

        const block = document.getElementById('paraphrase-result-block');
        const out = document.getElementById('inspect-paraphrase-text');
        btnQuickParaphrase.disabled = true;
        btnQuickParaphrase.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Rewriting...';
        appState.isParaphrasing = true;
        refreshHealth(true);

        try {
            const data = await apiRequest('/api/v1/rewrite', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text: sentenceText, tone: 'academic' }),
            });
            out.textContent = `"${data.rewritten_text}"`;
            block.classList.remove('hidden');
            refreshQuota();
            showToast('Segment rewritten.', 'success');
        } catch (err) {
            showToast(err.message, 'error');
        } finally {
            btnQuickParaphrase.disabled = false;
            btnQuickParaphrase.innerHTML = '<i class="fa-solid fa-pen-nib"></i> Paraphrase Segment';
            appState.isParaphrasing = false;
            refreshHealth(true);
        }
    }, 1200));

    return {
        restoreReport(reportData, jobId) {
            appState.uploadResponseData = reportData;
            appState.currentJobId = jobId;
            renderDocument(reportData);
            btnDownloadPdf.classList.remove('hidden');
            btnRunAnalysis.disabled = true;
            setMetaBadge('Archived');
            if (reportData.analysis) {
                renderAnalysisScore(reportData.analysis);
                applyPlagiarismHighlights(reportData.analysis);
            }
        },
    };
}
