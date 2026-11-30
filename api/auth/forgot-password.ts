import type { VercelRequest, VercelResponse } from '@vercel/node';
import { getAuthClient } from '../lib/supabase';
import { cors } from '../lib/auth';

export default async function handler(req: VercelRequest, res: VercelResponse) {
  cors(res);
  if (req.method === 'OPTIONS') return res.status(200).end();

  if (req.method === 'POST') {
    try {
      const { email } = req.body;
      if (!email) {
        return res.status(400).json({ status: 'error', message: 'Email is required' });
      }

      const { error } = await getAuthClient().auth.resetPasswordForEmail(email, {
        redirectTo: `${process.env.FRONTEND_URL || 'https://finflow-62zz.vercel.app'}/reset-password`
      });

      if (error) {
        return res.status(400).json({ status: 'error', message: error.message });
      }

      res.json({ status: 'success', message: 'Password reset email sent' });
    } catch (error) {
      console.error('Forgot password error:', error);
      res.status(500).json({ status: 'error', message: 'Failed to send reset email' });
    }
  } else {
    res.status(405).json({ status: 'error', message: 'Method not allowed' });
  }
}
