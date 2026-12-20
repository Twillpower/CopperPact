// EasyEDA SDK browser IIFE contract. Keep the menu adapter free of project data.
var edaEsbuildExportName = (() => {
  const id = "copperpact-assistant";
  async function openAssistant() {
    const frame = eda.sys_IFrame;
    if (frame.isIFrameAlreadyExist && await frame.isIFrameAlreadyExist(id)) {
      return frame.showIFrame(id);
    }
    return frame.openIFrame("/iframe/index.html", 448, 680, id, {
      title: "CopperPact 铜契", minimizeButton: true, maximizeButton: true, grayscaleMask: false,
    });
  }
  return { openAssistant };
})();
