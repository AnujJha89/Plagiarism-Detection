/**
 * Lemma Landing Page Motion Controller (anime.js)
 * Clean, restrained editorial entrance animations.
 */
import { animateLanding } from './modules/core/motion.js';

document.addEventListener('DOMContentLoaded', () => {
    animateLanding();

    document.querySelectorAll('a[href^="#"]').forEach((anchor) => {
        anchor.addEventListener('click', (e) => {
            const targetId = anchor.getAttribute('href');
            if (!targetId || targetId === '#') return;
            const targetEl = document.querySelector(targetId);
            if (targetEl) {
                e.preventDefault();
                targetEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
            }
        });
    });
});
