import { commonData } from './data/common';

/**
 * 架空のTODOプロトタイプ用の初期データ。利用先の認証ストアとは独立。
 */
export function seedLocalStorage(): void {
  localStorage.setItem('factory:mock:options', JSON.stringify(commonData));
}
