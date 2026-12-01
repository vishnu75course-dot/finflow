import type { VercelRequest, VercelResponse } from '@vercel/node';
import { getAuthClient } from '../lib/supabase.js';
import { cors } from '../lib/auth.js';
import {
  isSupabaseNetworkError,
  readLocalStore,
  signLocalToken,
  formatLocalUserResponse,
  comparePassword,
} from '../../utils/localAuthStore.js';

export default async function handler(req: VercelRequest, res: VercelResponse) {
  cors(res);
  if (req.method === 'OPTIONS') return res.status(200).end();

  if (req.method !== 'POST') {
    return res.status(405).json({ status: 'error', message: 'Method not allowed' });
  }

  try {
    const { email, password } = req.body || {};

    if (!email || !password) {
      return res.json({
        status: 'error',
        message: 'Email and password are required'
      });
    }

    const normalizedEmail = String(email).trim().toLowerCase();
    let supabaseNetworkFailed = false;

    try {
      const { data, error } = await getAuthClient().auth.signInWithPassword({
        email: normalizedEmail,
        password
      });

      if (error) {
        if (isSupabaseNetworkError(error)) {
          supabaseNetworkFailed = true;
        } else {
          return res.json({ status: 'error', message: error.message });
        }
      } else if (data?.user) {
        return res.json({
          status: 'success',
          data: {
            user: data.user,
            access_token: data.session?.access_token,
            refresh_token: data.session?.refresh_token
          }
        });
      }
    } catch (sbErr: any) {
      if (isSupabaseNetworkError(sbErr)) {
        supabaseNetworkFailed = true;
      } else {
        throw sbErr;
      }
    }

    if (supabaseNetworkFailed) {
      const store = readLocalStore();
      const user = store.users.find((u) => u.email.toLowerCase() === normalizedEmail);
      if (!user) {
        return res.json({ status: 'error', message: 'Invalid email or password' });
      }

      const validPassword = await comparePassword(password, user.password);
      if (!validPassword) {
        return res.json({ status: 'error', message: 'Invalid email or password' });
      }

      const token = signLocalToken(user);
      return res.json({
        status: 'success',
        data: {
          user: formatLocalUserResponse(user),
          access_token: token,
          refresh_token: token,
        }
      });
    }
  } catch (error: any) {
    console.error('Login error:', error);
    res.json({ status: 'error', message: error?.message || 'Login failed' });
  }
}
