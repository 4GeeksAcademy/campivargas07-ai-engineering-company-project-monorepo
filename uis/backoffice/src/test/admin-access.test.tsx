import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AdminPage from '@/app/backoffice/admin/page';
import { accessApi } from '@/lib/access-api';
import { AuthApiError } from '@/lib/auth/api';

const state = vi.hoisted(() => ({ rank: 3 }));

vi.mock('next/navigation', () => ({ useRouter: () => ({ replace: vi.fn() }) }));
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({
    loading: false,
    user: { user: { role_rank: state.rank } },
  }),
}));
vi.mock('@/lib/access-api', () => ({
  accessApi: {
    roles: vi.fn(), departments: vi.fn(), users: vi.fn(), assign: vi.fn(), locations: vi.fn(), assignLocations: vi.fn(),
    createRole: vi.fn(), renameRole: vi.fn(), createDepartment: vi.fn(),
    renameDepartment: vi.fn(), createUser: vi.fn(),
  },
}));

describe('admin access', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.rank = 3;
    vi.mocked(accessApi.roles).mockResolvedValue([
      { id: 'r1', code: 'employee', name: 'Employee', rank: 1 },
      { id: 'r2', code: 'supervisor', name: 'Supervisor', rank: 2 },
    ]);
    vi.mocked(accessApi.departments).mockResolvedValue([
      { id: 'd1', code: 'operations', name: 'Operations' },
      { id: 'd2', code: 'marketing', name: 'Marketing' },
    ]);
    vi.mocked(accessApi.users).mockResolvedValue({
      users: [{ id: '1', email: 'user@example.com', role: 'employee', role_id: 'r1', department_id: 'd1', is_active: true }],
    });
    vi.mocked(accessApi.assign).mockResolvedValue({});
    vi.mocked(accessApi.locations).mockResolvedValue(['MED-001']);
    vi.mocked(accessApi.assignLocations).mockResolvedValue(['MED-001', 'MIA-001']);
  });

  it('denies a supervisor opening the view directly', () => {
    state.rank = 2;
    render(<AdminPage />);
    expect(screen.getByText('Acceso denegado')).toBeInTheDocument();
    expect(accessApi.roles).not.toHaveBeenCalled();
  });

  it('changes each assignment axis independently', async () => {
    render(<AdminPage />);
    fireEvent.change(await screen.findByLabelText('Rol de user@example.com'), { target: { value: 'r2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Cambiar solo rol' }));
    await waitFor(() => expect(accessApi.assign).toHaveBeenCalledWith('1', { role_id: 'r2' }));
    fireEvent.change(screen.getByLabelText('Departamento de user@example.com'), { target: { value: 'd2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Cambiar solo departamento' }));
    await waitFor(() => expect(accessApi.assign).toHaveBeenCalledWith('1', { department_id: 'd2' }));
  });

  it('shows a denied state if server permissions have changed', async () => {
    vi.mocked(accessApi.roles).mockRejectedValue(new AuthApiError(403, 'Forbidden'));
    render(<AdminPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Acceso denegado');
  });

  it('reflects assignment changes returned by the server after a refresh', async () => {
    vi.mocked(accessApi.users)
      .mockResolvedValueOnce({ users: [{ id: '1', email: 'user@example.com', role: 'employee', role_id: 'r1', department_id: 'd1', is_active: true }] })
      .mockResolvedValueOnce({ users: [{ id: '1', email: 'user@example.com', role: 'supervisor', role_id: 'r2', department_id: 'd2', is_active: true }] });
    render(<AdminPage />);
    expect(await screen.findByLabelText('Rol de user@example.com')).toHaveValue('r1');
    fireEvent.click(screen.getByRole('button', { name: 'Cambiar solo rol' }));
    await waitFor(() => {
      expect(screen.getByLabelText('Rol de user@example.com')).toHaveValue('r2');
      expect(screen.getByLabelText('Departamento de user@example.com')).toHaveValue('d2');
    });
  });

  it('lets an admin explicitly assign user locations', async () => {
    render(<AdminPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Cargar sedes de user@example.com' }));
    const input = await screen.findByLabelText('Sedes de user@example.com (separadas por comas; vacío revoca todas)');
    expect(input).toHaveValue('MED-001');
    fireEvent.change(input, { target: { value: 'MED-001, MIA-001' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar sedes de user@example.com' }));
    await waitFor(() => expect(accessApi.assignLocations).toHaveBeenCalledWith('1', ['MED-001', 'MIA-001']));
  });
});
