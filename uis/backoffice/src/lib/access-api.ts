import { authApi } from './auth/api';

export interface AccessRole {
  id: string;
  code: string;
  name: string;
  rank: number;
}

export interface AccessDepartment {
  id: string;
  code: string;
  name: string;
}

export interface ManagedUser {
  id: string;
  email: string;
  role: string;
  role_id: string | null;
  department_id: string | null;
  is_active: boolean;
}

export const accessApi = {
  roles: () => authApi.request<AccessRole[]>('/roles'),
  departments: () => authApi.request<AccessDepartment[]>('/departments'),
  users: () => authApi.request<{ users: ManagedUser[] }>('/users'),
  createRole: (data: { code: string; name: string; rank: number }) =>
    authApi.request<AccessRole>('/roles', { method: 'POST', body: JSON.stringify(data) }),
  renameRole: (id: string, name: string) =>
    authApi.request<AccessRole>(`/roles/${id}`, { method: 'PUT', body: JSON.stringify({ name }) }),
  createDepartment: (data: { code: string; name: string }) =>
    authApi.request<AccessDepartment>('/departments', { method: 'POST', body: JSON.stringify(data) }),
  renameDepartment: (id: string, name: string) =>
    authApi.request<AccessDepartment>(`/departments/${id}`, { method: 'PUT', body: JSON.stringify({ name }) }),
  assign: (id: string, data: { role_id?: string; department_id?: string; activate?: boolean }) =>
    authApi.request(`/users/${id}/assignment`, { method: 'PATCH', body: JSON.stringify(data) }),
  locations: (id: string) => authApi.request<string[]>(`/users/${id}/locations`),
  assignLocations: (id: string, locations: string[]) =>
    authApi.request<string[]>(`/users/${id}/locations`, { method: 'PUT', body: JSON.stringify({ locations }) }),
  createUser: (data: { email: string; password: string; name?: string }) =>
    authApi.request('/users', { method: 'POST', body: JSON.stringify(data) }),
};
