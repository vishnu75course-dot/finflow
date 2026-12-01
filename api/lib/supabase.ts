import { createClient, SupabaseClient } from '@supabase/supabase-js';

const rawUrl = process.env.SUPABASE_URL;
const supabaseUrl = rawUrl ? rawUrl.replace(/\/rest\/v1\/?$/i, '').replace(/\/+$/, '') : rawUrl;
const supabaseServiceKey = process.env.SUPABASE_SERVICE_ROLE_KEY;

let rawSupabase: SupabaseClient | null = null;
if (supabaseUrl && supabaseServiceKey) {
  try {
    rawSupabase = createClient(supabaseUrl, supabaseServiceKey, {
      auth: {
        persistSession: false,
        autoRefreshToken: false
      }
    });
  } catch (e) {
    console.error('Failed to initialize Supabase client:', e);
  }
}

export const supabase: SupabaseClient = new Proxy({} as SupabaseClient, {
  get(_target, prop) {
    if (!rawSupabase) {
      throw new Error('Supabase client is not initialized (fetch failed fallback).');
    }
    return (rawSupabase as any)[prop];
  }
});

// Standard client using anon key for user-facing auth methods
export const getAuthClient = () => {
  const raw = process.env.SUPABASE_URL;
  const url = raw ? raw.replace(/\/rest\/v1\/?$/i, '').replace(/\/+$/, '') : raw;
  const anonKey = process.env.SUPABASE_ANON_KEY;
  if (!url || !anonKey) {
    throw new Error('Supabase URL or Anon Key is missing (fetch failed fallback).');
  }
  return createClient(url, anonKey, {
    auth: {
      persistSession: false,
      autoRefreshToken: false
    }
  });
};
