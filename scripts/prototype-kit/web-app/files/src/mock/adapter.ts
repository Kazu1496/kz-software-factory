import { AxiosError, AxiosHeaders, AxiosInstance, AxiosResponse, InternalAxiosRequestConfig } from "axios";
import { MockHandler, MockResult } from "./types";
import { baseHandlers } from "./handlers/base";
import { screenHandlers } from "./handlers/screens";

// 画面ごとのハンドラを先に見る（同じ API を画面用に上書きできるように）
const handlers: MockHandler[] = [...screenHandlers, ...baseHandlers];

/** 実際の API に近い待ち時間（ローディング表示の確認用） */
const LATENCY_MS = 150;

/**
 * NEXT_PUBLIC_SAMPLE_MOCK=1 のときだけ、axios のアダプタを差し替えて BE へ出さずに応答を返す。
 * getServerSideProps（サーバ）とブラウザのどちらの呼び出しも同じ定義で返る。
 * 定義の無い API は「200 + {}」で返し、[mock] 未定義の API とログに出す（サーバ側は dev サーバのログ、ブラウザ側はコンソール）。
 */
export const installMock = (client: AxiosInstance) => {
  if (process.env.NEXT_PUBLIC_SAMPLE_MOCK !== "1") return;
  client.defaults.adapter = mockAdapter;
};

const side = () => (typeof window === "undefined" ? "SSR" : "CSR");

const mockAdapter = async (config: InternalAxiosRequestConfig): Promise<AxiosResponse> => {
  const method = (config.method ?? "get").toUpperCase();
  const path = toPath(config);
  await new Promise((resolve) => setTimeout(resolve, LATENCY_MS));

  for (const handler of handlers) {
    if (handler.method !== method) continue;
    const params = match(handler.path, path);
    if (params) return respond(handler.respond(config, params), config, method, path);
  }
  console.warn(`[mock] 未定義の API: ${method} ${path} [${side()}]（200 + {} を返します）`);
  return respond({ body: {} }, config, method, path);
};

/** baseURL・オリジン・クエリを落として "api/..." の形にそろえる */
const toPath = (config: InternalAxiosRequestConfig) => {
  let url = config.url ?? "";
  const baseURL = config.baseURL ?? "";
  if (baseURL && url.startsWith(baseURL)) url = url.slice(baseURL.length);
  url = url.replace(/^https?:\/\/[^/]+/, "");
  return url.replace(/^\/+/, "").split("?")[0];
};

const match = (pattern: string | RegExp, path: string): Record<string, string> | null => {
  if (typeof pattern === "string") {
    return pattern.replace(/\/+$/, "") === path.replace(/\/+$/, "") ? {} : null;
  }
  const m = pattern.exec(path);
  return m ? { ...(m.groups ?? {}) } : null;
};

const respond = (result: MockResult, config: InternalAxiosRequestConfig, method: string, path: string) => {
  const status = result.status ?? 200;
  const response: AxiosResponse = {
    data: result.body,
    status,
    statusText: String(status),
    headers: new AxiosHeaders(),
    config,
  };
  if (status >= 400) {
    console.info(`[mock] ${method} ${path} → ${status}`);
    throw new AxiosError(`Request failed with status code ${status}`, AxiosError.ERR_BAD_REQUEST, config, null, response);
  }
  return response;
};
