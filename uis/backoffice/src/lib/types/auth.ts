/**
 * Auth types for Brasaland monorepo
 */

export interface LoginRequest {
  email: string;
  password: string;
}

export interface TokenResponse {
  access_token: string;
  token_type?: string;
}

export interface RegisterRequest {
  email: string;
  password: string;
  name?: string;
  phone?: string;
  address?: string;
}

export interface UserRegistrationResponse {
  detail: string;
  id: string;
}

export interface UserOut {
  id: string;
  email: string;
  role: string;
  is_active: boolean;
  role_id?: string | null;
  role_name?: string | null;
  role_rank?: number | null;
  department_id?: string | null;
  department_code?: string | null;
  department_name?: string | null;
}

export interface ProfileOut {
  id: string;
  user_id: string;
  name: string;
  phone: string;
  address: string;
}

export interface AuthMeResponse {
  user: UserOut & {
    uuid?: string | null;
    created_at: string;
  };
  profile: ProfileOut | null;
}

export interface ProfileUpdate {
  name?: string;
  phone?: string;
  address?: string;
}

export interface ForgotPasswordRequest {
  email: string;
}

export interface ResetPasswordRequest {
  token: string;
  new_password: string;
}

export interface ChangePasswordRequest {
  current_password: string;
  new_password: string;
}

export interface MessageResponse {
  detail: string;
  debug_reset_link?: string | null;
}
