import { Injectable } from '@angular/core';
import {
  HttpErrorResponse,
  HttpEvent,
  HttpHandler,
  HttpInterceptor,
  HttpRequest,
  HttpResponse,
} from '@angular/common/http';
import { Observable, of, throwError, timer } from 'rxjs';
import { mergeMap } from 'rxjs/operators';
import { environment } from '../environments/environment';
import { MockHandler, MockResult } from './types';
import { baseHandlers } from './handlers/base';
import { screenHandlers } from './handlers/screens';

// 画面ごとのハンドラを先に見る（同じ API を画面用に上書きできるように）
const handlers: MockHandler[] = [...screenHandlers, ...baseHandlers];

/** 実際の API に近い待ち時間（ローディング表示の確認用） */
const LATENCY_MS = 150;

/**
 * BE 宛てのリクエストを横取りし、handlers の定義から応答を返す。
 * 定義の無い API は「200 + 空オブジェクト」で返す（エラーを返すと ErrorInterceptor が別画面へ飛ばすため）。
 * 未定義の API はコンソールに出るので、それを見て handlers/screens に足していく。
 */
@Injectable()
export class MockHttpInterceptor implements HttpInterceptor {
  intercept(req: HttpRequest<unknown>, next: HttpHandler): Observable<HttpEvent<unknown>> {
    if (!req.url.startsWith(environment.backendUrl)) {
      return next.handle(req);
    }
    const path = req.url
      .slice(environment.backendUrl.length)
      .replace(/^\/+/, '')
      .split('?')[0];

    for (const handler of handlers) {
      if (handler.method !== req.method) {
        continue;
      }
      const params = match(handler.path, path);
      if (params) {
        return respond(handler.respond(req, params), req, path);
      }
    }
    console.warn(`[mock] 未定義の API: ${req.method} ${path}（200 + {} を返します）`);
    return respond({ body: {} }, req, path);
  }
}

function match(pattern: string | RegExp, path: string): Record<string, string> | null {
  if (typeof pattern === 'string') {
    return pattern.replace(/\/+$/, '') === path.replace(/\/+$/, '') ? {} : null;
  }
  const m = pattern.exec(path);
  return m ? { ...(m.groups ?? {}) } : null;
}

function respond(result: MockResult, req: HttpRequest<unknown>, path: string): Observable<HttpEvent<unknown>> {
  const status = result.status ?? 200;
  return timer(LATENCY_MS).pipe(
    mergeMap(() => {
      if (status >= 400) {
        console.info(`[mock] ${req.method} ${path} → ${status}`);
        return throwError(() => new HttpErrorResponse({ status, error: result.body, url: req.url }));
      }
      return of(new HttpResponse({ status, body: result.body, url: req.url }));
    }),
  );
}
