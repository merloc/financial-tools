export async function request(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({error: response.statusText}));
    throw Error(error.error || response.statusText);
  }
  return response.json();
}

export const api = {request};
