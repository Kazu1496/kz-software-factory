import { MockHandler } from '../types';

// Fictional TODO API. Map these routes to your application's generated client.
export const baseHandlers: MockHandler[] = [
  { method: 'GET', path: 'api/me/', respond: () => ({ body: { id: 1, name: 'Demo User' } }) },
  { method: 'GET', path: 'api/tasks/', respond: () => ({ body: { count: 1, results: [{ id: 1, title: 'Try the prototype', completed: false }] } }) },
  { method: 'POST', path: 'api/login/', respond: () => ({ body: { authenticated: true } }) },
  { method: 'POST', path: 'api/logout/', respond: () => ({ body: {} }) },
];
