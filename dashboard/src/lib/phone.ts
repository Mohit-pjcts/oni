/** Below this the page is one column with its places under the thumb. In rem like everything else, and the same number as in shell.css. */
export const isPhone = (): boolean => window.innerWidth < 51.25 * (parseFloat(getComputedStyle(document.documentElement).fontSize) || 16);
