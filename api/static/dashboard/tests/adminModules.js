// The administrator's pages import the parent dashboard's shared modules by their address on
// the server. This lets Node find them, for tests that import something of the admin pages.
import { register } from 'node:module';

const dashboard = new URL('../', import.meta.url).href;

register(
  'data:text/javascript,' +
    encodeURIComponent(`
      export function resolve(name, context, next) {
        const prefix = '/dashboard/static/';
        return next(name.startsWith(prefix) ? '${dashboard}' + name.slice(prefix.length) : name, context);
      }
    `)
);
