;
  try { Object.defineProperty(navigator, 'webdriver', { get: () => undefined }); } catch(e) {}
  try { Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => FP.cores }); } catch(e) {}
  try { Object.defineProperty(navigator, 'deviceMemory', { get: () => FP.ram }); } catch(e) {}
  try { Object.defineProperty(navigator, 'maxTouchPoints', { get: () => 5 }); } catch(e) {}
  try { Object.defineProperty(navigator, 'platform', { get: () => 'Linux armv8l' }); } catch(e) {}
  try {
    Object.defineProperty(navigator, 'userAgentData', {
      get: () => ({
        brands: [
          { brand: 'Chromium', version: FP.chrome_major },
          { brand: 'Google Chrome', version: FP.chrome_major },
          { brand: 'Not-A.Brand', version: '99' }
        ],
        mobile: true,
        platform: 'Android',
        getHighEntropyValues: async () => ({
          architecture: '',
          bitness: '',
          model: FP.model,
          platform: 'Android',
          platformVersion: FP.android_ver + '.0.0',
          uaFullVersion: FP.chrome_major + '.0.0.0',
          mobile: true
        })
      })
    });
  } catch(e) {}
  try {
    Object.defineProperty(navigator, 'connection', {
      get: () => ({ effectiveType: '4g', downlink: FP.downlink, rtt: FP.rtt, saveData: false })
    });
  } catch(e) {}
  try {
    navigator.getBattery = async () => ({
      charging: FP.charging,
      chargingTime: FP.charging ? 1800 : Infinity,
      dischargingTime: FP.charging ? Infinity : 14400,
      level: FP.battery_level
    });
  } catch(e) {}

  const patchWebGL = (proto) => {
    if (!proto || !proto.getParameter) return;
    const orig = proto.getParameter;
    proto.getParameter = function(param) {
      if (param === 37445) return FP.gpu_vendor;
      if (param === 37446) return FP.gpu_renderer;
      return orig.call(this, param);
    };
  };
  try { patchWebGL(WebGLRenderingContext.prototype); } catch(e) {}
  try { patchWebGL(WebGL2RenderingContext.prototype); } catch(e) {}

  try {
    const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function() {
      try {
        const ctx = this.getContext('2d');
        if (ctx && this.width > 0 && this.height > 0) {
          const img = ctx.getImageData(0, 0, 1, 1);
          img.data[0] = (img.data[0] + FP.canvas_noise[0] + 256) % 256;
          img.data[1] = (img.data[1] + FP.canvas_noise[1] + 256) % 256;
          ctx.putImageData(img, 0, 0);
        }
      } catch(e) {}
      return origToDataURL.apply(this, arguments);
    };
  } catch(e) {}

  try {
    const origGetChannelData = AudioBuffer.prototype.getChannelData;
    AudioBuffer.prototype.getChannelData = function() {
      const data = origGetChannelData.apply(this, arguments);
      if (data && data.length > 0) data[0] = data[0] + FP.audio_noise;
      return data;
    };
  } catch(e) {}
})();
