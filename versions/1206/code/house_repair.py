"""Protect a local drawing from the observed Select All → Backspace failure."""
RECOVERY_RULE = (
    "Preserve correct ink and completed elements. When a stroke is wrong, locate the "
    "defect and repair only that region. Undo once only if the bad stroke is the "
    "last canvas change; then inspect the result. Otherwise use a bounded local "
    "edit or inspect more closely. Do not clear, restart or delete a full-canvas "
    "selection to fix a local defect. Before calling a repair successful, verify "
    "both that the defect is gone and that earlier correct work remains."
)

_FULL_SELECTION = """() => {
    const el = document.activeElement;
    if (el && (el.isContentEditable || el.matches('textarea,input,[role="textbox"]'))) return false;
    const main = document.querySelector('canvas.main-canvas');
    const floating = document.querySelector('.selection > canvas');
    if (!main || !floating || !floating.getClientRects().length) return false;
    if (floating.width < main.width || floating.height < main.height) return false;
    const a = main.getBoundingClientRect(), b = floating.getBoundingClientRect();
    return a.width > 0 && a.height > 0 && b.left <= a.left + 0.5 && b.top <= a.top + 0.5 &&
        b.right >= a.right - 0.5 && b.bottom >= a.bottom - 0.5;
}"""

async def deletion_hold(page, action):
    if (action['action'] in ('key', 'hold')
            and str(action.get('value', '')).lower() in ('backspace', 'delete')
            and await page.evaluate(_FULL_SELECTION)):
        return ('full canvas selected; delete withheld to preserve completed work. '
                'Deselect, inspect the defect and repair only that region.')
    return None
