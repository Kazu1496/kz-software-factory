import type { InternalAxiosRequestConfig } from "axios";

export type MockResult = {
  /** 既定 200。400 以上を返すと AxiosError として投げる（Axios.isAxiosError で拾える） */
  status?: number;
  body: unknown;
};

export type MockHandler = {
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  /**
   * baseURL を除いたパス（例: "api/customer/area/"。末尾スラッシュの有無は問わない）。
   * 動的な部分は名前付きグループの正規表現で書く（例: /^api\/customer\/sample_app\/(?<id>\d+)\/?$/）
   */
  path: string | RegExp;
  respond: (config: InternalAxiosRequestConfig, params: Record<string, string>) => MockResult;
};
