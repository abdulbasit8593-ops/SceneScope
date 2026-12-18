// All motion goes through GSAP. Only transform and opacity are animated, so nothing triggers layout.
import gsap from 'gsap';
import { useGSAP } from '@gsap/react';
import { prefersReducedMotion } from './util';

gsap.registerPlugin(useGSAP);
gsap.defaults({ ease: 'power3.out', duration: 0.38 });

const reduced = prefersReducedMotion();
if (reduced) gsap.globalTimeline.timeScale(20); // effectively instant, but end states stay identical

export { gsap, useGSAP };

/** M3 "emphasized decelerate" entrance for a page or panel. */
export function enter(el: Element | null, y = 14) {
  if (!el) return;
  gsap.fromTo(el, { autoAlpha: 0, y }, { autoAlpha: 1, y: 0, duration: 0.42, clearProps: 'transform' });
}

export function stagger(targets: Element[] | NodeListOf<Element>, y = 12) {
  if (!targets.length) return;
  gsap.fromTo(targets, { autoAlpha: 0, y }, { autoAlpha: 1, y: 0, stagger: { each: 0.035, from: 'start' }, duration: 0.4, clearProps: 'transform' });
}

/** Count a number up in an element's text (header stats). */
export function countUp(el: HTMLElement | null, value: number, decimals = 0) {
  if (!el) return;
  const o = { v: 0 };
  gsap.to(o, {
    v: value,
    duration: 0.9,
    ease: 'power2.out',
    onUpdate: () => {
      el.textContent = o.v.toLocaleString(undefined, { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
    },
  });
}
