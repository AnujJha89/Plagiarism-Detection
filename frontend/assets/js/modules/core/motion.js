/**
 * Motion controller powered by anime.js.
 * Respects prefers-reduced-motion and keeps transitions calm and editorial.
 */

function prefersReducedMotion() {
    return typeof window !== 'undefined' &&
        window.matchMedia &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

function getAnime() {
    return typeof window !== 'undefined' ? window.anime : null;
}

export function animateLanding() {
    const anime = getAnime();
    if (!anime || prefersReducedMotion()) return;

    anime({
        targets: '.anim-hero',
        translateY: [18, 0],
        opacity: [0, 1],
        duration: 680,
        delay: anime.stagger(90),
        easing: 'easeOutExpo',
    });

    anime({
        targets: '.anim-card',
        translateY: [22, 0],
        opacity: [0, 1],
        duration: 750,
        delay: 220,
        easing: 'easeOutExpo',
    });

    anime({
        targets: '.anim-feature',
        translateY: [16, 0],
        opacity: [0, 1],
        duration: 620,
        delay: anime.stagger(100, { start: 320 }),
        easing: 'easeOutCubic',
    });
}

export function animateViewEnter(element) {
    const anime = getAnime();
    if (!element || !anime || prefersReducedMotion()) return;

    anime.remove(element);
    anime({
        targets: element,
        opacity: [0, 1],
        translateY: [10, 0],
        duration: 320,
        easing: 'easeOutCubic',
    });
}

export function animateCounter(element, targetValue, suffix = '%') {
    if (!element) return;
    const anime = getAnime();
    if (!anime || prefersReducedMotion()) {
        element.textContent = `${Math.round(targetValue)}${suffix}`;
        return;
    }

    const state = { val: 0 };
    anime({
        targets: state,
        val: Number(targetValue) || 0,
        round: 1,
        duration: 650,
        easing: 'easeOutExpo',
        update() {
            element.textContent = `${state.val}${suffix}`;
        },
    });
}

export function animateToastIn(element) {
    const anime = getAnime();
    if (!element || !anime || prefersReducedMotion()) return;

    anime({
        targets: element,
        translateY: [12, 0],
        opacity: [0, 1],
        duration: 240,
        easing: 'easeOutCubic',
    });
}

export function animateToastOut(element, onDone) {
    const anime = getAnime();
    if (!element || !anime || prefersReducedMotion()) {
        if (onDone) onDone();
        return;
    }

    anime({
        targets: element,
        translateY: [0, 8],
        opacity: [1, 0],
        duration: 200,
        easing: 'easeInCubic',
        complete: onDone,
    });
}

export function animateModalIn(element) {
    const anime = getAnime();
    if (!element || !anime || prefersReducedMotion()) return;

    anime({
        targets: element,
        scale: [0.96, 1],
        opacity: [0, 1],
        duration: 240,
        easing: 'easeOutCubic',
    });
}
