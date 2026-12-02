export async function api(path, body, method = "POST", decode) {
  const normalizedMethod = String(method || "POST").toUpperCase();
  let options;
  if (body !== undefined) {
    options = {
      method: normalizedMethod,
      headers: {
        "Content-Type": "application/json",
        "X-Ergora-Request": "1",
      },
      body: JSON.stringify(body),
    };
  } else if (
    normalizedMethod !== "POST" &&
    normalizedMethod !== "GET" &&
    normalizedMethod !== "HEAD"
  ) {
    options = {
      method: normalizedMethod,
      headers: {
        "X-Ergora-Request": "1",
      },
    };
  } else {
    options = {};
  }
  const response = await fetch(path, options);
  if (response.ok) return decode ? decode(response) : response.json();
  const raw = await response.text();
  let result;
  try {
    result = raw ? JSON.parse(raw) : {};
  } catch {
    result = { error: raw.trim() || `HTTP ${response.status}` };
  }
  const error = new Error(
    result.error ||
      (typeof result.detail === "string"
        ? result.detail
        : result.detail !== undefined
          ? JSON.stringify(result.detail)
          : "") ||
      `HTTP ${response.status}`,
  );
  error.status = response.status;
  error.response = result;
  throw error;
}
