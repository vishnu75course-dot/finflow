import type { VercelRequest, VercelResponse } from '@vercel/node';
import { getAuthClient } from '../lib/supabase';
import { cors } from '../lib/auth';

export default async function handler(req: VercelRequest, res: VercelResponse) {
  cors(res);
  if (req.method === 'OPTIONS') return res.status(200).end();

  if (req.method !== 'POST') {
    return res.status(405).json({ status: 'error', message: 'Method not allowed' });
  }

  try {
    const { email, password } = req.body;

    if (!email || !password) {
      return res.status(400).json({ 
        status: 'error', 
        message: 'Email and password are required' 
      });
    }

    const { data, error } = await getAuthClient().auth.signInWithPassword({
      email,
      password
    });

    if (error) {
      return res.status(401).json({ status: 'error', message: error.message });
    }

    res.json({ 
      status: 'success', 
      data: { 
        user: data.user, 
        access_token: data.session?.access_token,
        refresh_token: data.session?.refresh_token
      }
    });
  } catch (error) {
    console.error('Login error:', error);
    res.status(500).json({ status: 'error', message: 'Login failed' });
  }
}
