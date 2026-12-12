/** Development-only switches. No credential form or service control exists in the product pages. */
export const development = {
  mode:'FIXTURE' as 'FIXTURE'|'HTTP',
  baseUrl:'',
  token:null as string|null,
  pollFallbackMs:2000,
  trackRefreshMs:10000,
};
