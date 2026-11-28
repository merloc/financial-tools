(function (global) {
  async function request(url, options) {
    const response = await fetch(url, options);
    if (!response.ok) {
      const error = await response.json().catch(() => ({error: response.statusText}));
      throw Error(error.error || response.statusText);
    }
    return response.json();
  }
  global.WorkbenchAPI = {request};
})(window);
