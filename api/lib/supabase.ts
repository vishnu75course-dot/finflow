import { createClient } from '@supabase/supabase-js';

// Admin client for DB queries and admin auth actions.
// Uses service role key to bypass RLS.
export const supabase = createClient(
  process.env.SUPABASE_URL || '',
  process.env.SUPABASE_SERVICE_ROLE_KEY || '',
  {
    auth: {
      persistSession: false,
      autoRefreshToken: false
    }
  }
);

// Standard client using anon key for user-facing auth methods
export const getAuthClient = () => {
  return createClient(
    process.env.SUPABASE_URL || '',
    process.env.SUPABASE_ANON_KEY || '',
    {
      auth: {
        persistSession: false,
        autoRefreshToken: false
      }
    }
  );
};
