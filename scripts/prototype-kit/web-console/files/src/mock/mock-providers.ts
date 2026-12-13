import { Provider } from '@angular/core';

/**
 * 通常のビルドでは空。`ng serve -c mock` のときだけ mock-providers.mock.ts に差し替わる（angular.json の fileReplacements）。
 */
export const mockProviders: Provider[] = [];
