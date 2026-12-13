import { HttpRequest } from '@angular/common/http';

export interface MockResult {
  /** 既定 200。400 以上を返すと HttpErrorResponse として流れる */
  status?: number;
  body: unknown;
}

export interface MockHandler {
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  /**
   * backendUrl を除いたパス（例: 'api/me/'。末尾スラッシュの有無は問わない）。
   * 動的な部分は名前付きグループの正規表現で書く（例: /^api\/admin\/tasks\/(?<id>\d+)\/?$/）
   */
  path: string | RegExp;
  respond: (req: HttpRequest<unknown>, params: Record<string, string>) => MockResult;
}
