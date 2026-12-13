import { Provider } from '@angular/core';
import { HTTP_INTERCEPTORS } from '@angular/common/http';
import { MockHttpInterceptor } from './mock-http.interceptor';
import { seedLocalStorage } from './seed';

// ログイン画面を通らずに /manage/* へ入れるよう、ログイン時に保存される値を先に入れておく
seedLocalStorage();

console.info('[mock] モックモードで起動しています。BE には接続しません。');

export const mockProviders: Provider[] = [{ provide: HTTP_INTERCEPTORS, useClass: MockHttpInterceptor, multi: true }];
