// EasyEDA SDK browser IIFE contract. Keep the menu adapter free of project data.
var edaEsbuildExportName = (() => {
  const id = "copperpact-assistant";
  let pending;
  async function show() {
    const frame = eda.sys_IFrame;
    // The *other* EDA window contains the drawing. Stay against the left
    // edge of the host so narrowing it never hides our control strip.
    const size = eda.sys_Window?.getViewportSize?.() || {};
    const width = Math.max(1, Math.min(400, (size.width || 432) - 32));
    const height = Math.max(1, Math.min(860, (size.height || 752) - 72));
    const anchor = { x: 8, y: 8 };
    if (frame.isIFrameAlreadyExist && await frame.isIFrameAlreadyExist(id)) {
      const shown = await frame.showIFrame(id);
      if (shown && frame.modifyIFrame) await frame.modifyIFrame(id, { ...anchor, width, height });
      return shown;
    }
    return frame.openIFrame("/iframe/index.html", width, height, id, {
      ...anchor, title: "CopperPact 铜契", minimizeButton: true, maximizeButton: false, grayscaleMask: false,
    });
  }
  function openAssistant() {
    if (!pending) pending = show().finally(() => { pending = null; });
    return pending;
  }
  return { openAssistant };
})();
