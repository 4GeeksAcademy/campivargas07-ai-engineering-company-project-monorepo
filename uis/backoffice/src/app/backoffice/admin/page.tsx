'use client';

import { FormEvent, useCallback, useEffect, useState } from 'react';
import { AuthGuard } from '@/components/auth-guard';
import { BackofficeHeader } from '@/components/backoffice-header';
import { accessApi, AccessDepartment, AccessRole, ManagedUser } from '@/lib/access-api';
import { useAuth } from '@/lib/auth';
import { AuthApiError } from '@/lib/auth/api';

function AdminContent() {
  const { user, loading } = useAuth();
  const [roles, setRoles] = useState<AccessRole[]>([]);
  const [departments, setDepartments] = useState<AccessDepartment[]>([]);
  const [users, setUsers] = useState<ManagedUser[]>([]);
  const [locations, setLocations] = useState<Record<string, string>>({});
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const isAdmin = (user?.user.role_rank ?? 0) >= 3;

  const load = useCallback(async () => {
    const [roleList, departmentList, userList] = await Promise.all([
      accessApi.roles(), accessApi.departments(), accessApi.users(),
    ]);
    setRoles(roleList);
    setDepartments(departmentList);
    setUsers(userList.users);
  }, []);

  const handleError = useCallback((err: unknown) => {
    if (err instanceof AuthApiError && err.status === 403) {
      setRoles([]);
      setDepartments([]);
      setUsers([]);
      setLocations({});
    }
    setError(err instanceof AuthApiError && err.status === 403
      ? 'Acceso denegado. Tus permisos pueden haber cambiado.'
      : err instanceof Error ? err.message : 'Error en la solicitud');
  }, []);

  useEffect(() => {
    if (isAdmin) load().catch(handleError);
  }, [isAdmin, load, handleError]);

  async function submit(event: FormEvent<HTMLFormElement>, action: (data: FormData) => Promise<unknown>) {
    event.preventDefault();
    const form = event.currentTarget;
    setError('');
    setMessage('');
    try {
      await action(new FormData(form));
      await load();
      setMessage('Cambios guardados.');
    } catch (err) {
      handleError(err);
    }
  }

  if (loading) return <p>Verificando permisos...</p>;
  if (!isAdmin) return <main className="container bo-main"><h2>Acceso denegado</h2><p>Solo Admin puede administrar usuarios, roles y departamentos.</p></main>;

  return (
    <div className="backoffice-page">
      <BackofficeHeader activeView="admin" badge="Administración" />
      <main className="container bo-main">
        <h2>Roles y departamentos</h2>
        {error && <p role="alert">{error}</p>}
        {message && <p role="status">{message}</p>}
        <section>
          <h3>Roles</h3>
          {roles.map(role => (
            <form key={role.id} onSubmit={event => submit(event, data => accessApi.renameRole(role.id, String(data.get('name'))))}>
              <span>{role.code} · rango {role.rank} </span>
              <input key={role.name} aria-label={`Nombre de rol ${role.code}`} name="name" defaultValue={role.name} required maxLength={150} />
              <button type="submit">Guardar rol</button>
            </form>
          ))}
          <form onSubmit={event => submit(event, data => accessApi.createRole({
            code: String(data.get('code')), name: String(data.get('name')), rank: Number(data.get('rank')),
          }))}>
            <input name="code" aria-label="Código del nuevo rol" placeholder="Código" required />
            <input name="name" aria-label="Nombre del nuevo rol" placeholder="Nombre" required />
            <select name="rank" aria-label="Rango del nuevo rol" defaultValue="1">
              <option value="1">Empleado</option><option value="2">Supervisor</option><option value="3">Admin</option>
            </select>
            <button type="submit">Crear rol</button>
          </form>
        </section>
        <section>
          <h3>Departamentos</h3>
          {departments.map(department => (
            <form key={department.id} onSubmit={event => submit(event, data => accessApi.renameDepartment(department.id, String(data.get('name'))))}>
              <span>{department.code} </span>
              <input key={department.name} aria-label={`Nombre de departamento ${department.code}`} name="name" defaultValue={department.name} required maxLength={150} />
              <button type="submit">Guardar departamento</button>
            </form>
          ))}
          <form onSubmit={event => submit(event, data => accessApi.createDepartment({
            code: String(data.get('code')), name: String(data.get('name')),
          }))}>
            <input name="code" aria-label="Código del nuevo departamento" placeholder="Código" required />
            <input name="name" aria-label="Nombre del nuevo departamento" placeholder="Nombre" required />
            <button type="submit">Crear departamento</button>
          </form>
        </section>
        <section>
          <h3>Usuarios</h3>
          <form onSubmit={event => submit(event, data => accessApi.createUser({
            email: String(data.get('email')), password: String(data.get('password')),
            name: String(data.get('name')) || undefined,
          }))}>
            <input name="email" type="email" aria-label="Email de nuevo usuario" placeholder="Email" required />
            <input name="name" aria-label="Nombre de nuevo usuario" placeholder="Nombre" />
            <input name="password" type="password" aria-label="Contraseña de nuevo usuario" placeholder="Contraseña" required />
            <button type="submit">Crear usuario pendiente</button>
          </form>
          {users.map(account => (
            <div key={account.id}>
              <h4>{account.email} {!account.is_active && '(pendiente)'}</h4>
              <button type="button" onClick={() => {
                accessApi.locations(account.id)
                  .then(items => setLocations(current => ({ ...current, [account.id]: items.join(', ') })))
                  .catch(handleError);
              }}>Cargar sedes de {account.email}</button>
              {locations[account.id] !== undefined && (
                <form onSubmit={event => submit(event, async data => {
                  const items = String(data.get('locations')).split(',').map(value => value.trim()).filter(Boolean);
                  const saved = await accessApi.assignLocations(account.id, items);
                  setLocations(current => ({ ...current, [account.id]: saved.join(', ') }));
                })}>
                  <label>
                    Sedes de {account.email} (separadas por comas; vacío revoca todas)
                    <input name="locations" value={locations[account.id]} onChange={event => {
                      const value = event.target.value;
                      setLocations(current => ({ ...current, [account.id]: value }));
                    }} />
                  </label>
                  <button type="submit">Guardar sedes de {account.email}</button>
                </form>
              )}
              {!account.role_id || !account.department_id ? (
                <form onSubmit={event => submit(event, data => accessApi.assign(account.id, {
                  role_id: String(data.get('role_id')), department_id: String(data.get('department_id')), activate: true,
                }))}>
                  <select name="role_id" aria-label={`Rol inicial de ${account.email}`} required defaultValue="">
                    <option value="" disabled>Seleccionar rol</option>
                    {roles.map(role => <option key={role.id} value={role.id}>{role.name}</option>)}
                  </select>
                  <select name="department_id" aria-label={`Departamento inicial de ${account.email}`} required defaultValue="">
                    <option value="" disabled>Seleccionar departamento</option>
                    {departments.map(department => <option key={department.id} value={department.id}>{department.name}</option>)}
                  </select>
                  <button type="submit">Asignar y activar</button>
                </form>
              ) : (
                <>
                  <form onSubmit={event => submit(event, data => accessApi.assign(account.id, { role_id: String(data.get('role_id')) }))}>
                    <select key={account.role_id} name="role_id" aria-label={`Rol de ${account.email}`} defaultValue={account.role_id}>
                      {roles.map(role => <option key={role.id} value={role.id}>{role.name}</option>)}
                    </select>
                    <button type="submit">Cambiar solo rol</button>
                  </form>
                  <form onSubmit={event => submit(event, data => accessApi.assign(account.id, { department_id: String(data.get('department_id')) }))}>
                    <select key={account.department_id} name="department_id" aria-label={`Departamento de ${account.email}`} defaultValue={account.department_id}>
                      {departments.map(department => <option key={department.id} value={department.id}>{department.name}</option>)}
                    </select>
                    <button type="submit">Cambiar solo departamento</button>
                  </form>
                  {!account.is_active && (
                    <button type="button" onClick={() => {
                      setError('');
                      accessApi.assign(account.id, { role_id: account.role_id!, activate: true })
                        .then(load).then(() => setMessage('Cuenta activada.')).catch(handleError);
                    }}>Activar usuario</button>
                  )}
                </>
              )}
            </div>
          ))}
        </section>
      </main>
    </div>
  );
}

export default function AdminPage() {
  return <AuthGuard><AdminContent /></AuthGuard>;
}
