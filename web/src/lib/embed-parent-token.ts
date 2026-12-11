/**
 * 嵌在父页面里时，收下 blade-embed-token，只放内存。
 * 给同源 /api 和 /socket.io 补 Authorization: Bearer。不写 Cookie，也不写入 localStorage。
 * 直接打开页面时不安装。不观察 DOM。
 */

let token = "";
let resolveToken: (value: string) => void = () => {};
let tokenReady = new Promise<string>((resolve) => {
  resolveToken = resolve;
});
let installed = false;

function acceptToken(value: string) {
  const next = value.trim().replace(/^Bearer\s+/i, "").replace(/^"(.*)"$/, "$1").trim();
  if (!next || !/^[\x21-\x7e]+$/.test(next)) return;
  token = next;
  resolveToken(next);
}

function isSameOriginApi(value: string): boolean {
  try {
    const url = new URL(value, window.location.href);
    if (url.origin !== window.location.origin) return false;
    return url.pathname === "/api"
      || url.pathname.startsWith("/api/")
      || url.pathname === "/socket.io"
      || url.pathname.startsWith("/socket.io/");
  } catch {
    return false;
  }
}

function withBearer(headers: HeadersInit | undefined, value: string): Headers {
  const next = new Headers(headers || undefined);
  next.set("Authorization", `Bearer ${value}`);
  return next;
}

export function installEmbedParentToken() {
  if (window.parent === window || installed) return;
  installed = true;

  window.addEventListener("message", (event) => {
    if (event.source !== window.parent) return;
    const data = event.data as { type?: unknown; token?: unknown } | null;
    if (!data || data.type !== "blade-embed-token" || typeof data.token !== "string") return;
    acceptToken(data.token);
  });

  const nativeFetch = window.fetch.bind(window);
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const requestUrl = input instanceof Request ? input.url : String(input);
    if (!isSameOriginApi(requestUrl)) return nativeFetch(input, init);
    const send = (value: string) => {
      if (input instanceof Request) {
        return nativeFetch(new Request(input, { ...init, headers: withBearer(init?.headers ?? input.headers, value) }));
      }
      return nativeFetch(input, { ...init, headers: withBearer(init?.headers, value) });
    };
    return token ? send(token) : tokenReady.then(send);
  };

  const nativeOpen = XMLHttpRequest.prototype.open;
  const nativeSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (
    this: XMLHttpRequest & { __bladeEmbedApi?: boolean },
  ) {
    this.__bladeEmbedApi = isSameOriginApi(String(arguments[1] ?? ""));
    return nativeOpen.apply(this, arguments as unknown as Parameters<typeof nativeOpen>);
  };
  XMLHttpRequest.prototype.send = function (
    this: XMLHttpRequest & { __bladeEmbedApi?: boolean },
    body?: Document | XMLHttpRequestBodyInit | null,
  ) {
    if (!this.__bladeEmbedApi) return nativeSend.call(this, body);
    const xhr = this;
    const send = (value: string) => {
      if (xhr.readyState !== XMLHttpRequest.OPENED) return;
      xhr.setRequestHeader("Authorization", `Bearer ${value}`);
      nativeSend.call(xhr, body);
    };
    if (token) send(token);
    else void tokenReady.then(send);
  };
}
