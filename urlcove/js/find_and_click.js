(doClick) => {
                    const isVisible = (el) => {
                        if (!el) return false;
                        const st = window.getComputedStyle(el);
                        if (!st || st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
                        const r = el.getBoundingClientRect();
                        return r.width > 12 && r.height > 12;
                    };
                    const isDisabled = (el) => {
                        if (el.disabled || el.getAttribute('aria-disabled') === 'true') return true;
                        const cls = (el.className || '').toString().toLowerCase();
                        return /\bdisabled\b/.test(cls);
                    };
                    const isAdLike = (el) => {
                        const cls = (el.className || '').toString().toLowerCase();
                        const id = (el.id || '').toString().toLowerCase();
                        return /ad-|ads-|banner|sponsor|promo/.test(cls + ' ' + id);
                    };
                    const prioritySelectors = [
                        '#article-continue-footer button.primary-button',
                        '#VerifyBtn',
                        '#verifybtn',
                        'a.get-link',
                        'button.get-link',
                        'a#get-link',
                        'button.primary-button',
                        'a.btn, button.btn, input[type="submit"], input[type="button"], [role="button"]',
                        'button, a'
                    ];
                    const actionRe = /^(get\s*final\s*link|continue\s*to\s*article|open\s*-?\s*continue|go\s*to\s*link|get\s*link|unlock\s*link|generate\s*link|click\s*here\s*to\s*verify|verify|continue|next|proceed|download\s*link|visit\s*link|skip\s*ad)$/i;
                    const looseRe = /(get\s*final\s*link|continue\s*to\s*article|open\s*-?\s*continue|go\s*to\s*link|get\s*link|unlock\s*link|generate\s*link|verify|continue|proceed)/i;
                    const waitRe = /(please\s*wait|wait\s*\d+\s*s|seconds?\s*left|loading|checking)/i;

                    const seen = new Set();
                    const candidates = [];
                    for (const sel of prioritySelectors) {
                        for (const el of document.querySelectorAll(sel)) {
                            if (seen.has(el)) continue;
                            seen.add(el);
                            if (!isVisible(el) || isDisabled(el) || isAdLike(el)) continue;
                            const raw = (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
                            if (!raw || raw.length > 60 || waitRe.test(raw)) continue;
                            if (el.tagName === 'A' && el.getAttribute('href') === '#article-continue-footer') continue;
                            if (actionRe.test(raw)) {
                                candidates.push({ el, txt: raw, score: 2 });
                            } else if (looseRe.test(raw)) {
                                candidates.push({ el, txt: raw, score: 1 });
                            }
                        }
                    }
                    candidates.sort((a, b) => b.score - a.score);
                    if (!candidates.length) return { found: false };
                    const best = candidates[0];
                    if (doClick) {
                        best.el.scrollIntoView({ behavior: 'instant', block: 'center' });
                        best.el.click();
                    }
                    return { found: true, text: best.txt };
                }