import type { VercelRequest, VercelResponse } from '@vercel/node';
import { getAuthClient, supabase } from '../lib/supabase';
import { cors } from '../lib/auth';

export default async function handler(req: VercelRequest, res: VercelResponse) {
  cors(res);
  if (req.method === 'OPTIONS') return res.status(200).end();

  if (req.method === 'POST') {
    try {
      const { password } = req.body;
      const authHeader = req.headers.authorization;
      
      if (!password) {
        return res.status(400).json({ status: 'error', message: 'Password is required' });
      }
      if (!authHeader) {
        return res.status(401).json({ status: 'error', message: 'Authorization required' });
      }

      const token = authHeader.replace('Bearer ', '');
      const { data: { user } } = await getAuthClient().auth.getUser(token);
      
      const { error } = await supabase.auth.admin.updateUserById(
        user?.id || '',
        { password }
      );

      if (error) {
        return res.status(400).json({ status: 'error', message: error.message });
      }

      res.json({ status: 'success', message: 'Password updated successfully' });
    } catch (error) {
      console.error('Reset password error:', error);
      res.status(500).json({ status: 'error', message: 'Password reset failed' });
    }
  } else {
    res.status(405).json({ status: 'error', message: 'Method not allowed' });
  }
}
