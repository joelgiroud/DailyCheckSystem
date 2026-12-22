"""
Blueprint web principal de Check (Auth, Contacto TI, Marcajes y Solicitudes).

Depende únicamente de Flask, la librería estándar y contratos puros de las
capas de aplicación/dominio (sin SQLAlchemy, SQLite ni Werkzeug).
"""

import calendar
from datetime import date, datetime, time, timedelta, timezone
import logging
from typing import Any
from zoneinfo import ZoneInfo

from flask import (
    Blueprint,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from src.adapters.inbound.web.seguridad import (
    CLAVE_SESION_EMP_NUM,
    CLAVE_SESION_USR_NAME,
    UsuarioSesion,
    limpiar_sesion_y_rotar_csrf,
    obtener_o_crear_csrf_token,
    obtener_usuario_actual,
    renderizar_error,
    requerir_sesion,
    requerir_supervisor,
    validar_csrf_peticion_actual,
    validar_next_url,
)
from src.application.exceptions import (
    AccionNoDisponibleError,
    AuditoriaMarcajeIncompletaError,
    AuditoriaSolicitudIncompletaError,
    ConflictoSecuenciaSolicitudError,
    CredencialesInvalidasError,
    EmpleadoNoEncontradoError,
    ErrorAplicacion,
    ErrorPersistencia,
    MarcajeDuplicadoRecienteError,
    MarcajeNoPermitidoError,
    PermisoDenegadoError,
    SecuenciaMarcajeInvalidaError,
    SolicitudDuplicadaError,
    SolicitudNoEncontradaError,
    SolicitudNoPermitidaError,
    SolicitudYaDecididaError,
)
from src.application.ports.identidad import (
    RepositorioEmpleadosRegistro,
    RepositorioUsuarios,
)
from src.application.ports.marcajes import RepositorioMarcajes
from src.application.ports.solicitudes_marcaje import (
    RepositorioSolicitudesMarcaje,
)
from src.application.use_cases.autorizacion import AutorizacionJerarquia
from src.application.use_cases.login import Login
from src.application.use_cases.logout import Logout
from src.application.use_cases.proyeccion_marcajes import (
    ORIGEN_CORRECCION_APROBADA,
    ORIGEN_OLVIDO_APROBADO,
    ProyectorEventosJornada,
)
from src.application.use_cases.registrar_marcaje import RegistrarMarcaje
from src.application.use_cases.resultados import MENSAJE_CREDENCIALES_INVALIDAS
from src.application.use_cases.solicitar_contacto import SolicitarContactoTI
from src.application.use_cases.solicitudes_marcaje import (
    AprobarSolicitud,
    RechazarSolicitud,
    SolicitarCorreccion,
)
from src.domain.identidad import EmpleadoRegistro
from src.domain.jornada import (
    CalculadorJornada,
    EstadoDiaMarcaje,
    determinar_estado_dia,
    rango_utc_para_fecha,
    rango_utc_para_fechas,
)
from src.domain.marcaje import (
    TIPO_ENTRADA,
    TIPO_SALIDA,
    TIPOS_MARCAJE_MVP,
    normalizar_m_type,
)
from src.domain.solicitud_marcaje import (
    MAX_LONGITUD_SOL_DESCRIPTION,
    EstadoSolicitud,
    SolicitudMarcaje,
)

logger = logging.getLogger(__name__)

_ANIO_MIN = 2000
_ANIO_MAX = 2100

_ETIQUETAS_ESTADO_DIA: dict[EstadoDiaMarcaje, str] = {
    EstadoDiaMarcaje.SIN_INICIO: "Sin inicio",
    EstadoDiaMarcaje.EN_JORNADA: "En jornada",
    EstadoDiaMarcaje.COMPLETO: "Completo",
    EstadoDiaMarcaje.INCONSISTENTE: "Inconsistente (requiere revisión)",
}

_ETIQUETAS_ESTADO_DIA_CORTO: dict[EstadoDiaMarcaje, str] = {
    EstadoDiaMarcaje.SIN_INICIO: "Sin inicio",
    EstadoDiaMarcaje.EN_JORNADA: "En jornada",
    EstadoDiaMarcaje.COMPLETO: "Completo",
    EstadoDiaMarcaje.INCONSISTENTE: "Inconsistente",
}

_ETIQUETAS_ORIGEN: dict[str, str] = {
    "marcaje": "Registro original",
    ORIGEN_CORRECCION_APROBADA: "Corrección aprobada",
    ORIGEN_OLVIDO_APROBADO: "Olvido aprobado",
}

_ETIQUETAS_ESTADO_SOLICITUD: dict[EstadoSolicitud, str] = {
    EstadoSolicitud.PENDIENTE: "Pendiente",
    EstadoSolicitud.APROBADA: "Aprobada",
    EstadoSolicitud.RECHAZADA: "Rechazada",
}

_ESTADOS_FILTRO_PROPIO: dict[str, EstadoSolicitud] = {
    "pending": EstadoSolicitud.PENDIENTE,
    "approved": EstadoSolicitud.APROBADA,
    "refused": EstadoSolicitud.RECHAZADA,
}

_ESTADOS_FILTRO_EQUIPO: dict[str, EstadoSolicitud] = {
    "approved": EstadoSolicitud.APROBADA,
    "refused": EstadoSolicitud.RECHAZADA,
}

_MSG_CSRF_INVALIDO = (
    "Solicitud inválida o expirada. Recarga la página e intenta nuevamente."
)
_MSG_SERVICIO_NO_DISPONIBLE = "Servicio temporalmente no disponible."
_MSG_SERVICIO_REINTENTAR = (
    "Servicio temporalmente no disponible. Intenta nuevamente."
)
_MSG_ERROR_INTERNO = "Ocurrió un error interno. Intenta nuevamente."
_MSG_SESION_INACTIVA = (
    "Tu sesión fue cerrada porque la cuenta ya no está activa."
)


def _nombre_completo(empleado: EmpleadoRegistro) -> str:
    return f"{empleado.emp_fname} {empleado.emp_lname}".strip()


def _formatear_hora_local(
    instante_utc: datetime | None,
    zona: ZoneInfo,
) -> str | None:
    if instante_utc is None:
        return None
    return instante_utc.astimezone(zona).strftime("%H:%M:%S")


def _formatear_fecha_hora_local(
    instante_utc: datetime | None,
    zona: ZoneInfo,
) -> str | None:
    if instante_utc is None:
        return None
    return instante_utc.astimezone(zona).strftime("%Y-%m-%d %H:%M:%S")


def _formatear_duracion_hm(duracion: timedelta | None) -> str | None:
    if duracion is None:
        return None
    total_minutos = max(0, int(duracion.total_seconds() // 60))
    horas, minutos = divmod(total_minutos, 60)
    return f"{horas:02d}:{minutos:02d}"


def _parsear_entero_positivo(valor: object) -> int | None:
    if not isinstance(valor, str):
        return None
    limpio = valor.strip()
    if not limpio.isascii() or not limpio.isdigit():
        return None
    numero = int(limpio)
    return numero if numero >= 1 else None


def _parsear_fecha_iso(valor: str) -> date | None:
    limpio = valor.strip()
    if not limpio:
        return None
    try:
        return date.fromisoformat(limpio)
    except ValueError:
        return None


def _parsear_hora_local(valor: str) -> time | None:
    limpio = valor.strip()
    if not limpio:
        return None
    try:
        parsed = time.fromisoformat(limpio)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return None
    return parsed


def _resolver_local_a_utc(
    fecha_local: date,
    hora_local: time,
    zona: ZoneInfo,
    desambiguacion: str | None,
) -> tuple[datetime | None, list[dict[str, str]], str | None]:
    """Convierte fecha+hora local a UTC manejando huecos y pliegues DST."""
    naive = datetime.combine(fecha_local, hora_local)
    dt0 = naive.replace(tzinfo=zona, fold=0)
    dt1 = naive.replace(tzinfo=zona, fold=1)

    utc0 = dt0.astimezone(timezone.utc)
    utc1 = dt1.astimezone(timezone.utc)

    existe_0 = utc0.astimezone(zona).replace(tzinfo=None) == naive
    existe_1 = utc1.astimezone(zona).replace(tzinfo=None) == naive
    if not existe_0 and not existe_1:
        return (
            None,
            [],
            "La hora local indicada no existe en esa fecha por cambio de "
            "horario. Selecciona otra hora.",
        )

    if utc0 != utc1:
        opciones = [
            {
                "valor": "fold0",
                "etiqueta": (
                    "Primera ocurrencia "
                    f"({dt0.strftime('%Y-%m-%d %H:%M:%S %Z%z')})"
                ),
            },
            {
                "valor": "fold1",
                "etiqueta": (
                    "Segunda ocurrencia "
                    f"({dt1.strftime('%Y-%m-%d %H:%M:%S %Z%z')})"
                ),
            },
        ]
        if desambiguacion == "fold0":
            return utc0, opciones, None
        if desambiguacion == "fold1":
            return utc1, opciones, None
        return (
            None,
            opciones,
            "La hora local indicada ocurre dos veces por cambio de horario. "
            "Selecciona la ocurrencia correspondiente.",
        )

    return (utc0 if existe_0 else utc1), [], None


def _parsear_filtros_asistencias(
    hoy_local: date,
) -> tuple[int, int, str, date, date, str | None]:
    invalido = False

    raw_anio = request.args.get("anio", "").strip()
    if raw_anio:
        try:
            anio = int(raw_anio)
            if not (_ANIO_MIN <= anio <= _ANIO_MAX):
                raise ValueError
        except ValueError:
            anio = hoy_local.year
            invalido = True
    else:
        anio = hoy_local.year

    raw_mes = request.args.get("mes", "").strip()
    if raw_mes:
        try:
            mes = int(raw_mes)
            if not (1 <= mes <= 12):
                raise ValueError
        except ValueError:
            mes = hoy_local.month
            invalido = True
    else:
        mes = hoy_local.month

    raw_quincena = request.args.get("quincena", "").strip()
    if raw_quincena in ("", "1", "2"):
        quincena = raw_quincena
    else:
        quincena = ""
        invalido = True

    ultimo_dia = calendar.monthrange(anio, mes)[1]
    if quincena == "1":
        desde = date(anio, mes, 1)
        hasta = date(anio, mes, 15)
    elif quincena == "2":
        desde = date(anio, mes, 16)
        hasta = date(anio, mes, ultimo_dia)
    else:
        desde = date(anio, mes, 1)
        hasta = date(anio, mes, ultimo_dia)

    aviso = (
        "Algunos filtros no eran válidos y se ajustaron al periodo disponible."
        if invalido
        else None
    )
    return anio, mes, quincena, desde, hasta, aviso


def _serializar_solicitud_resumen(
    sol: SolicitudMarcaje,
    zona: ZoneInfo,
) -> dict[str, Any]:
    return {
        "sol_ID": sol.sol_ID,
        "estado_etiqueta": _ETIQUETAS_ESTADO_SOLICITUD[sol.sol_status],
        "hora_propuesta_local": _formatear_fecha_hora_local(
            sol.sol_newtime,
            zona,
        ),
        "motivo": sol.sol_description,
        "creada_local": _formatear_fecha_hora_local(
            sol.sol_created_at,
            zona,
        ),
        "decidida_local": _formatear_fecha_hora_local(
            sol.sol_decided_at,
            zona,
        ),
    }


def crear_blueprint_web(
    *,
    login: Login,
    logout: Logout,
    solicitar_contacto: SolicitarContactoTI,
    autorizacion: AutorizacionJerarquia,
    repositorio_empleados: RepositorioEmpleadosRegistro,
    repositorio_usuarios: RepositorioUsuarios,
    repositorio_marcajes: RepositorioMarcajes,
    repositorio_solicitudes: RepositorioSolicitudesMarcaje,
    proyector_eventos: ProyectorEventosJornada,
    registrar_marcaje: RegistrarMarcaje,
    solicitar_correccion: SolicitarCorreccion,
    aprobar_solicitud: AprobarSolicitud,
    rechazar_solicitud: RechazarSolicitud,
    calculador_jornada: CalculadorJornada,
) -> Blueprint:
    """Construye el blueprint 'web' con sus dependencias inyectadas."""
    bp = Blueprint("web", __name__)
    zona_nombre = calculador_jornada.regla.timezone
    zona = calculador_jornada.regla.zona

    def _hoy_local() -> date:
        return datetime.now(timezone.utc).astimezone(zona).date()

    def _serializar_solicitud_tabla(
        sol: SolicitudMarcaje,
        cache_empleados: dict[str, EmpleadoRegistro | None],
    ) -> dict[str, Any]:
        def _obtener_emp(emp_num: str) -> EmpleadoRegistro | None:
            if emp_num not in cache_empleados:
                cache_empleados[emp_num] = (
                    repositorio_empleados.obtener_por_emp_num(emp_num)
                )
            return cache_empleados[emp_num]

        solicitante = _obtener_emp(sol.sol_requester_id)
        aprobador = (
            _obtener_emp(sol.sol_approver_id)
            if sol.sol_approver_id is not None
            else None
        )
        return {
            "sol_ID": sol.sol_ID,
            "clase": "Olvido" if sol.es_olvido else "Corrección",
            "fecha_local": sol.sol_fecha_local.isoformat(),
            "tipo": sol.sol_eventtype,
            "hora_original_local": _formatear_fecha_hora_local(
                sol.sol_prevtime,
                zona,
            ),
            "hora_propuesta_local": _formatear_fecha_hora_local(
                sol.sol_newtime,
                zona,
            ),
            "motivo": sol.sol_description,
            "estado_etiqueta": _ETIQUETAS_ESTADO_SOLICITUD[sol.sol_status],
            "solicitante_id": sol.sol_requester_id,
            "solicitante_nombre": (
                _nombre_completo(solicitante)
                if solicitante is not None
                else sol.sol_requester_id
            ),
            "solicitante_activo": (
                solicitante.is_active if solicitante is not None else False
            ),
            "aprobador_id": sol.sol_approver_id,
            "aprobador_nombre": (
                _nombre_completo(aprobador)
                if aprobador is not None
                else sol.sol_approver_id
            ),
            "creada_local": _formatear_fecha_hora_local(
                sol.sol_created_at,
                zona,
            ),
            "decidida_local": _formatear_fecha_hora_local(
                sol.sol_decided_at,
                zona,
            ),
        }

    @bp.app_context_processor
    def _inyectar_contexto_base() -> dict[str, Any]:
        usuario = obtener_usuario_actual()
        return {
            "usuario_actual": usuario,
            "csrf_token": obtener_o_crear_csrf_token,
            "mostrar_sidebar": usuario is not None,
        }

    @bp.before_app_request
    def _proteger_csrf_y_revalidar_sesion() -> Any:
        g.usuario_actual = None

        if request.method == "POST" and request.blueprint == "web":
            if not validar_csrf_peticion_actual():
                return renderizar_error(
                    "Solicitud no válida",
                    _MSG_CSRF_INVALIDO,
                    403,
                    mostrar_sidebar=False,
                )

        if request.endpoint in (None, "static"):
            return None

        emp_num = session.get(CLAVE_SESION_EMP_NUM)
        if not emp_num:
            return None

        # POST /logout debe ejecutarse aunque el empleado haya sido dado de
        # baja en caliente para auditar la acción 2 y limpiar la cookie.
        if request.endpoint == "web.logout_post":
            return None

        try:
            empleado = repositorio_empleados.obtener_por_emp_num(emp_num)
            usuario = repositorio_usuarios.obtener_por_emp_num(emp_num)
            if (
                empleado is None
                or empleado.is_active is not True
                or usuario is None
            ):
                limpiar_sesion_y_rotar_csrf()
                flash(_MSG_SESION_INACTIVA, "warning")
                return redirect(url_for("web.login_get"))

            es_sup = autorizacion.es_supervisor(
                empleado.emp_num,
                solo_activos=False,
            )
        except (ErrorPersistencia, AccionNoDisponibleError) as error:
            logger.error(
                "Error revalidando sesión activa (%s).",
                type(error).__name__,
            )
            return renderizar_error(
                "Servicio no disponible",
                _MSG_SERVICIO_NO_DISPONIBLE,
                503,
                mostrar_sidebar=False,
            )

        g.usuario_actual = UsuarioSesion(
            emp_num=empleado.emp_num,
            usr_name=usuario.usr_name,
            emp_fname=empleado.emp_fname,
            emp_lname=empleado.emp_lname,
            emp_pos=empleado.emp_pos,
            emp_reg=empleado.emp_reg,
            boss_id=empleado.boss_id,
            es_supervisor=es_sup,
        )
        return None

    @bp.app_errorhandler(PermisoDenegadoError)
    def _manejar_permiso_denegado(_error: PermisoDenegadoError) -> Any:
        return renderizar_error(
            "Acceso denegado",
            "No tienes permisos para acceder a este recurso.",
            403,
        )

    @bp.app_errorhandler(EmpleadoNoEncontradoError)
    def _manejar_empleado_no_encontrado(
        _error: EmpleadoNoEncontradoError,
    ) -> Any:
        return renderizar_error(
            "Empleado no encontrado",
            "El empleado indicado no existe.",
            404,
        )

    @bp.app_errorhandler(404)
    def _manejar_404(_error: Any) -> Any:
        return renderizar_error(
            "Página no encontrada",
            "La ruta solicitada no existe.",
            404,
            mostrar_sidebar=obtener_usuario_actual() is not None,
        )

    @bp.app_errorhandler(405)
    def _manejar_405(_error: Any) -> Any:
        return renderizar_error(
            "Método no permitido",
            "El método HTTP utilizado no está permitido para esta ruta.",
            405,
            mostrar_sidebar=obtener_usuario_actual() is not None,
        )

    @bp.app_errorhandler(500)
    def _manejar_500(error: Any) -> Any:
        logger.error("Error interno no controlado (%s).", type(error).__name__)
        return renderizar_error(
            "Error interno",
            _MSG_ERROR_INTERNO,
            500,
            mostrar_sidebar=False,
        )

    @bp.route("/login", methods=["GET"])
    def login_get() -> Any:
        if obtener_usuario_actual() is not None:
            return redirect(url_for("web.inicio_view"))

        next_url = validar_next_url(request.args.get("next")) or ""
        return render_template(
            "login.html",
            error=None,
            usr_name="",
            next_url=next_url,
            mostrar_sidebar=False,
        )

    @bp.route("/login", methods=["POST"])
    def login_post() -> Any:
        if obtener_usuario_actual() is not None:
            return redirect(url_for("web.inicio_view"))

        usr_name_raw = request.form.get("usr_name", "")
        password_raw = request.form.get("password", "")
        next_url = validar_next_url(request.form.get("next"))

        try:
            resultado = login.ejecutar(usr_name_raw, password_raw)
        except CredencialesInvalidasError:
            return (
                render_template(
                    "login.html",
                    error=MENSAJE_CREDENCIALES_INVALIDAS,
                    usr_name=usr_name_raw,
                    next_url=next_url or "",
                    mostrar_sidebar=False,
                ),
                401,
            )
        except (AccionNoDisponibleError, ErrorPersistencia) as error:
            logger.error("Fallo de servicio en login (%s).", type(error).__name__)
            return (
                render_template(
                    "login.html",
                    error=_MSG_SERVICIO_NO_DISPONIBLE,
                    usr_name=usr_name_raw,
                    next_url=next_url or "",
                    mostrar_sidebar=False,
                ),
                503,
            )
        except Exception as error:
            logger.error("Excepción inesperada en login (%s).", type(error).__name__)
            return renderizar_error(
                "Error interno",
                _MSG_ERROR_INTERNO,
                500,
                mostrar_sidebar=False,
            )

        limpiar_sesion_y_rotar_csrf()
        session[CLAVE_SESION_EMP_NUM] = resultado.emp_num
        session[CLAVE_SESION_USR_NAME] = resultado.usr_name
        nombre = f"{resultado.emp_fname} {resultado.emp_lname}".strip()
        flash(f"Bienvenido, {nombre}.", "success")
        return redirect(next_url or url_for("web.inicio_view"))

    @bp.route("/logout", methods=["POST"])
    def logout_post() -> Any:
        emp_num = session.get(CLAVE_SESION_EMP_NUM)
        if not emp_num:
            limpiar_sesion_y_rotar_csrf()
            return redirect(url_for("web.login_get"))

        auditoria_ok = True
        try:
            logout.ejecutar(emp_num)
        except (ErrorAplicacion, ValueError) as error:
            auditoria_ok = False
            logger.error(
                "No se pudo auditar logout (%s).",
                type(error).__name__,
            )
        finally:
            limpiar_sesion_y_rotar_csrf()

        if auditoria_ok:
            flash("Sesión cerrada correctamente.", "success")
        else:
            flash(
                "Sesión cerrada localmente; no fue posible registrar el "
                "evento.",
                "warning",
            )
        return redirect(url_for("web.login_get"))

    @bp.route("/contacto-ti", methods=["GET"])
    def contacto_ti_get() -> Any:
        return render_template(
            "contacto_ti.html",
            error=None,
            contacto="",
            mensaje="",
            mostrar_sidebar=obtener_usuario_actual() is not None,
        )

    @bp.route("/contacto-ti", methods=["POST"])
    def contacto_ti_post() -> Any:
        usuario = obtener_usuario_actual()
        contacto_raw = request.form.get("contacto", "")
        mensaje_raw = request.form.get("mensaje", "")
        actor_emp = usuario.emp_num if usuario is not None else None
        contacto_param: str | None = contacto_raw if contacto_raw != "" else None

        try:
            solicitar_contacto.ejecutar(
                mensaje_raw,
                actor_emp_num=actor_emp,
                contacto=contacto_param,
            )
        except ValueError as error:
            return (
                render_template(
                    "contacto_ti.html",
                    error=str(error),
                    contacto=contacto_raw,
                    mensaje=mensaje_raw,
                    mostrar_sidebar=usuario is not None,
                ),
                400,
            )
        except (
            EmpleadoNoEncontradoError,
            AccionNoDisponibleError,
            ErrorPersistencia,
        ) as error:
            logger.error(
                "Fallo de servicio en contacto TI (%s).",
                type(error).__name__,
            )
            return (
                render_template(
                    "contacto_ti.html",
                    error=_MSG_SERVICIO_NO_DISPONIBLE,
                    contacto=contacto_raw,
                    mensaje=mensaje_raw,
                    mostrar_sidebar=usuario is not None,
                ),
                503,
            )

        flash(
            "Tu solicitud de contacto con TI fue registrada correctamente.",
            "success",
        )
        return redirect(url_for("web.contacto_ti_get"))

    @bp.route("/", methods=["GET"])
    @requerir_sesion
    def inicio_view() -> Any:
        usuario = obtener_usuario_actual()
        assert usuario is not None

        hoy_local = _hoy_local()
        inicio_utc, fin_utc = rango_utc_para_fecha(hoy_local, zona_nombre)
        eventos_dia = proyector_eventos.obtener_eventos_dia(
            usuario.emp_num,
            inicio_utc,
            fin_utc,
        )
        estado_dia = determinar_estado_dia(eventos_dia)

        if estado_dia is EstadoDiaMarcaje.SIN_INICIO:
            puede_registrar = True
            siguiente_tipo: str | None = TIPO_ENTRADA
        elif estado_dia is EstadoDiaMarcaje.EN_JORNADA:
            puede_registrar = True
            siguiente_tipo = TIPO_SALIDA
        else:
            puede_registrar = False
            siguiente_tipo = None

        marcajes_dia = [
            {
                "tipo": ev.m_type,
                "hora_local": _formatear_hora_local(ev.m_time, zona),
                "origen_etiqueta": _ETIQUETAS_ORIGEN.get(ev.origen, ev.origen),
                "m_id": ev.m_id,
                "solicitud_id": ev.solicitud_id,
            }
            for ev in eventos_dia
        ]

        return render_template(
            "home.html",
            fecha_local=hoy_local.isoformat(),
            zona_nombre=zona_nombre,
            estado_dia=estado_dia.value,
            estado_dia_etiqueta=_ETIQUETAS_ESTADO_DIA[estado_dia],
            puede_registrar=puede_registrar,
            siguiente_tipo=siguiente_tipo,
            marcajes_dia=marcajes_dia,
            mostrar_sidebar=True,
        )

    @bp.route("/marcajes", methods=["POST"])
    @requerir_sesion
    def registrar_marcaje_post() -> Any:
        usuario = obtener_usuario_actual()
        assert usuario is not None

        hoy_local = _hoy_local()
        inicio_utc, fin_utc = rango_utc_para_fecha(hoy_local, zona_nombre)
        try:
            eventos_dia = proyector_eventos.obtener_eventos_dia(
                usuario.emp_num,
                inicio_utc,
                fin_utc,
            )
        except (AccionNoDisponibleError, ErrorPersistencia) as error:
            logger.error(
                "Error leyendo marcajes del día (%s).",
                type(error).__name__,
            )
            flash(_MSG_SERVICIO_REINTENTAR, "error")
            return redirect(url_for("web.inicio_view"))

        estado_dia = determinar_estado_dia(eventos_dia)
        if estado_dia is EstadoDiaMarcaje.SIN_INICIO:
            siguiente_tipo = TIPO_ENTRADA
        elif estado_dia is EstadoDiaMarcaje.EN_JORNADA:
            siguiente_tipo = TIPO_SALIDA
        elif estado_dia is EstadoDiaMarcaje.COMPLETO:
            flash(
                "Tu jornada de hoy ya está completa; no se permiten más "
                "marcajes.",
                "warning",
            )
            return redirect(url_for("web.inicio_view"))
        else:
            flash(
                "Tu registro del día presenta una inconsistencia y requiere "
                "revisión.",
                "error",
            )
            return redirect(url_for("web.inicio_view"))

        try:
            resultado = registrar_marcaje.ejecutar(
                actor_emp_num=usuario.emp_num,
                m_type=siguiente_tipo,
            )
        except MarcajeDuplicadoRecienteError as error:
            flash(str(error), "warning")
            return redirect(url_for("web.inicio_view"))
        except SecuenciaMarcajeInvalidaError as error:
            flash(str(error), "warning")
            return redirect(url_for("web.inicio_view"))
        except MarcajeNoPermitidoError as error:
            flash(str(error), "error")
            return redirect(url_for("web.inicio_view"))
        except AuditoriaMarcajeIncompletaError:
            flash(
                "Tu marcaje quedó registrado, pero no fue posible completar "
                "el registro de auditoría.",
                "warning",
            )
            return redirect(url_for("web.inicio_view"))
        except (AccionNoDisponibleError, ErrorPersistencia) as error:
            logger.error(
                "Error persistiendo marcaje (%s).",
                type(error).__name__,
            )
            flash(_MSG_SERVICIO_REINTENTAR, "error")
            return redirect(url_for("web.inicio_view"))

        hora_local = resultado.m_time.astimezone(zona).strftime("%H:%M:%S")
        flash(
            f"Asistencia registrada ({resultado.m_type}) a las {hora_local}.",
            "success",
        )
        return redirect(url_for("web.inicio_view"))

    @bp.route("/asistencias", methods=["GET"])
    @requerir_sesion
    def asistencias_view() -> Any:
        usuario = obtener_usuario_actual()
        assert usuario is not None

        hoy_local = _hoy_local()
        anio, mes, quincena, desde, hasta, aviso = (
            _parsear_filtros_asistencias(hoy_local)
        )
        desde_utc, hasta_utc = rango_utc_para_fechas(
            desde,
            hasta,
            calculador_jornada.regla,
        )
        eventos = proyector_eventos.obtener_eventos_dia(
            usuario.emp_num,
            desde_utc,
            hasta_utc,
        )
        resumen = calculador_jornada.calcular_periodo(
            desde,
            hasta,
            eventos,
            fecha_referencia=hoy_local,
        )

        filas: list[dict[str, Any]] = []
        for dia in resumen.dias:
            primer_ev_entrada = next(
                (ev for ev in dia.eventos if ev.m_type == TIPO_ENTRADA),
                None,
            )
            ultimo_ev_salida = next(
                (
                    ev
                    for ev in reversed(dia.eventos)
                    if ev.m_type == TIPO_SALIDA
                ),
                None,
            )
            filas.append(
                {
                    "fecha": dia.fecha.isoformat(),
                    "entrada_hora": _formatear_hora_local(
                        dia.primera_entrada,
                        zona,
                    ),
                    "entrada_origen": (
                        primer_ev_entrada.origen
                        if primer_ev_entrada is not None
                        else None
                    ),
                    "entrada_id": (
                        primer_ev_entrada.m_id
                        if (
                            primer_ev_entrada is not None
                            and primer_ev_entrada.m_id is not None
                            and primer_ev_entrada.origen == "marcaje"
                        )
                        else None
                    ),
                    "salida_hora": _formatear_hora_local(
                        dia.ultima_salida,
                        zona,
                    ),
                    "salida_origen": (
                        ultimo_ev_salida.origen
                        if ultimo_ev_salida is not None
                        else None
                    ),
                    "salida_id": (
                        ultimo_ev_salida.m_id
                        if (
                            ultimo_ev_salida is not None
                            and ultimo_ev_salida.m_id is not None
                            and ultimo_ev_salida.origen == "marcaje"
                        )
                        else None
                    ),
                    "es_habil": dia.es_dia_habil,
                    "duracion_bruta": _formatear_duracion_hm(
                        dia.duracion_bruta
                    ),
                    "clasificacion": dia.clasificacion.value.upper(),
                    "estado_marcaje": _ETIQUETAS_ESTADO_DIA_CORTO[
                        dia.estado_marcaje
                    ],
                    "estado_revision": (
                        "Incompleta / Requiere revisión"
                        if dia.requiere_revision
                        else "OK"
                    ),
                }
            )

        total_duracion_hm = (
            _formatear_duracion_hm(resumen.total_duracion_bruta) or "00:00"
        )
        return render_template(
            "asistencias.html",
            desde=desde.isoformat(),
            hasta=hasta.isoformat(),
            zona_nombre=zona_nombre,
            aviso=aviso,
            anio=anio,
            mes=mes,
            quincena=quincena,
            resumen=resumen,
            total_duracion_hm=total_duracion_hm,
            filas=filas,
            puede_solicitar=usuario.boss_id is not None,
            mostrar_sidebar=True,
        )

    @bp.route("/solicitudes", methods=["GET"])
    @requerir_sesion
    def solicitudes_view() -> Any:
        usuario = obtener_usuario_actual()
        assert usuario is not None

        hoy_local = _hoy_local()
        aviso_propias = None
        aviso_equipo = None

        raw_estado = request.args.get("estado", "").strip().lower()
        if raw_estado in _ESTADOS_FILTRO_PROPIO:
            estado_propio = raw_estado
            estado_filtro_propio: EstadoSolicitud | None = (
                _ESTADOS_FILTRO_PROPIO[raw_estado]
            )
        elif raw_estado == "":
            estado_propio = ""
            estado_filtro_propio = None
        else:
            estado_propio = ""
            estado_filtro_propio = None
            aviso_propias = (
                "Algunos filtros no eran válidos y se restablecieron."
            )

        raw_desde = request.args.get("desde", "").strip()
        raw_hasta = request.args.get("hasta", "").strip()
        desde_dt = _parsear_fecha_iso(raw_desde) if raw_desde else None
        hasta_dt = _parsear_fecha_iso(raw_hasta) if raw_hasta else None

        desde_utc: datetime | None = None
        hasta_utc: datetime | None = None
        if (raw_desde and desde_dt is None) or (raw_hasta and hasta_dt is None):
            aviso_propias = (
                "El rango de fechas no era válido y no se aplicó."
            )
            raw_desde = ""
            raw_hasta = ""
        elif desde_dt is not None and hasta_dt is not None:
            if desde_dt > hasta_dt:
                aviso_propias = (
                    "La fecha inicial no puede ser posterior a la fecha final."
                )
                raw_desde = ""
                raw_hasta = ""
            else:
                desde_utc, _ = rango_utc_para_fecha(desde_dt, zona_nombre)
                _, hasta_utc = rango_utc_para_fecha(hasta_dt, zona_nombre)
        elif desde_dt is not None:
            desde_utc, _ = rango_utc_para_fecha(desde_dt, zona_nombre)
            fin_ref = max(hoy_local, desde_dt)
        elif hasta_dt is not None:
            inicio_ref = min(date(_ANIO_MIN, 1, 1), hasta_dt)
            desde_utc, _ = rango_utc_para_fecha(
                inicio_ref,
                zona_nombre,
            )
            _, hasta_utc = rango_utc_para_fecha(hasta_dt, zona_nombre)

        cache_empleados: dict[str, EmpleadoRegistro | None] = {}
        propias = repositorio_solicitudes.listar_por_solicitante(
            usuario.emp_num,
            estado=estado_filtro_propio,
            desde_utc=desde_utc,
            hasta_utc=hasta_utc,
        )
        mis_solicitudes = [
            _serializar_solicitud_tabla(sol, cache_empleados)
            for sol in propias
        ]

        estado_equipo = ""
        pendientes_equipo: list[dict[str, Any]] = []
        decididas_equipo: list[dict[str, Any]] = []
        if usuario.es_supervisor:
            reportes = autorizacion.listar_reportes_directos(
                usuario.emp_num,
                solo_activos=False,
            )
            for emp in reportes:
                cache_empleados[emp.emp_num] = emp
            reportes_ids = [emp.emp_num for emp in reportes]

            pendientes_raw = repositorio_solicitudes.listar_por_solicitantes(
                reportes_ids,
                estado=EstadoSolicitud.PENDIENTE,
            )
            pendientes_equipo = [
                _serializar_solicitud_tabla(sol, cache_empleados)
                for sol in pendientes_raw
            ]

            raw_eq = request.args.get("estado_equipo", "").strip().lower()
            if raw_eq in _ESTADOS_FILTRO_EQUIPO:
                estado_equipo = raw_eq
                decididas_raw = (
                    repositorio_solicitudes.listar_por_solicitantes(
                        reportes_ids,
                        estado=_ESTADOS_FILTRO_EQUIPO[raw_eq],
                    )
                )
            elif raw_eq == "":
                estado_equipo = ""
                todas_raw = repositorio_solicitudes.listar_por_solicitantes(
                    reportes_ids,
                    estado=None,
                )
                decididas_raw = [
                    sol
                    for sol in todas_raw
                    if sol.sol_status is not EstadoSolicitud.PENDIENTE
                ]
            else:
                estado_equipo = ""
                aviso_equipo = (
                    "El filtro del equipo no era válido y se restableció."
                )
                todas_raw = repositorio_solicitudes.listar_por_solicitantes(
                    reportes_ids,
                    estado=None,
                )
                decididas_raw = [
                    sol
                    for sol in todas_raw
                    if sol.sol_status is not EstadoSolicitud.PENDIENTE
                ]

            decididas_equipo = [
                _serializar_solicitud_tabla(sol, cache_empleados)
                for sol in decididas_raw
            ]

        return render_template(
            "solicitudes.html",
            zona_nombre=zona_nombre,
            puede_solicitar=usuario.boss_id is not None,
            aviso_filtro_propias=aviso_propias,
            estado_propio=estado_propio,
            desde_creacion=raw_desde,
            hasta_creacion=raw_hasta,
            mis_solicitudes=mis_solicitudes,
            es_supervisor=usuario.es_supervisor,
            estado_equipo=estado_equipo,
            aviso_filtro_equipo=aviso_equipo,
            pendientes_equipo=pendientes_equipo,
            decididas_equipo=decididas_equipo,
            mostrar_sidebar=True,
        )

    @bp.route("/solicitudes/nueva", methods=["GET"])
    @requerir_sesion
    def solicitar_correccion_get() -> Any:
        usuario = obtener_usuario_actual()
        assert usuario is not None

        raw_event_id = request.args.get("event_id", "").strip()
        if raw_event_id:
            event_id = _parsear_entero_positivo(raw_event_id)
            if event_id is None:
                return renderizar_error(
                    "Solicitud no válida",
                    "El identificador de marcaje indicado no es válido.",
                    400,
                )
            marcaje = repositorio_marcajes.obtener_por_id(event_id)
            if marcaje is None or marcaje.m_emp != usuario.emp_num:
                return renderizar_error(
                    "Marcaje no encontrado",
                    "El marcaje indicado no existe o no te pertenece.",
                    404,
                )
            if marcaje.m_type not in TIPOS_MARCAJE_MVP:
                return renderizar_error(
                    "Solicitud no válida",
                    "El tipo de marcaje indicado no admite correcciones.",
                    400,
                )

            dt_local = marcaje.m_time.astimezone(zona)
            existente = repositorio_solicitudes.obtener_por_event_id(event_id)
            bloqueada = existente is not None or usuario.boss_id is None
            error_msg = None
            if existente is not None:
                error_msg = (
                    "Ya existe una solicitud registrada para este marcaje."
                )
            elif usuario.boss_id is None:
                error_msg = (
                    "No cuentas con un supervisor directo asignado para "
                    "resolver solicitudes."
                )

            return render_template(
                "solicitud_form.html",
                modo="correccion",
                error=error_msg,
                tipo=marcaje.m_type,
                zona_nombre=zona_nombre,
                sol_event_id=event_id,
                fecha_original_local=dt_local.date().isoformat(),
                hora_original_local=dt_local.strftime("%H:%M:%S"),
                fecha_local=dt_local.date().isoformat(),
                hora_local=dt_local.strftime("%H:%M:%S"),
                opciones_horario=[],
                desambiguacion_horario="",
                sol_description="",
                max_longitud_motivo=MAX_LONGITUD_SOL_DESCRIPTION,
                bloqueada=bloqueada,
                solicitud_existente=(
                    _serializar_solicitud_resumen(existente, zona)
                    if existente is not None
                    else None
                ),
                mostrar_sidebar=True,
            )

        raw_fecha = request.args.get("fecha", "").strip()
        raw_tipo = request.args.get("tipo", "").strip()
        fecha_olvido = _parsear_fecha_iso(raw_fecha)
        if fecha_olvido is None:
            return renderizar_error(
                "Solicitud no válida",
                "La fecha indicada para reportar el olvido no es válida.",
                400,
            )
        try:
            tipo_norm = normalizar_m_type(raw_tipo)
        except ValueError:
            tipo_norm = ""
        if tipo_norm not in TIPOS_MARCAJE_MVP:
            return renderizar_error(
                "Solicitud no válida",
                "El tipo de marcaje indicado para el olvido no es válido.",
                400,
            )

        existente = repositorio_solicitudes.obtener_olvido(
            usuario.emp_num,
            fecha_olvido,
            tipo_norm,
        )
        bloqueada = existente is not None or usuario.boss_id is None
        error_msg = None
        if existente is not None:
            error_msg = (
                "Ya existe una solicitud de olvido para esta fecha y tipo "
                "de marcaje."
            )
        elif usuario.boss_id is None:
            error_msg = (
                "No cuentas con un supervisor directo asignado para "
                "resolver solicitudes."
            )

        hora_sugerida = (
            "09:00:00" if tipo_norm == TIPO_ENTRADA else "18:00:00"
        )
        return render_template(
            "solicitud_form.html",
            modo="olvido",
            error=error_msg,
            tipo=tipo_norm,
            zona_nombre=zona_nombre,
            sol_event_id=None,
            fecha_original_local=None,
            hora_original_local=None,
            fecha_local=fecha_olvido.isoformat(),
            hora_local=hora_sugerida,
            opciones_horario=[],
            desambiguacion_horario="",
            sol_description="",
            max_longitud_motivo=MAX_LONGITUD_SOL_DESCRIPTION,
            bloqueada=bloqueada,
            solicitud_existente=(
                _serializar_solicitud_resumen(existente, zona)
                if existente is not None
                else None
            ),
            mostrar_sidebar=True,
        )

    @bp.route("/solicitudes", methods=["POST"])
    @requerir_sesion
    def nueva_solicitud_post() -> Any:
        usuario = obtener_usuario_actual()
        assert usuario is not None

        raw_event_id = request.form.get("sol_event_id", "").strip()
        raw_eventtype = request.form.get("sol_eventtype", "").strip()
        raw_fecha = request.form.get("fecha_local", "").strip()
        raw_hora = request.form.get("hora_local", "").strip()
        raw_desamb = request.form.get("desambiguacion_horario", "").strip()
        raw_desc = request.form.get("sol_description", "")

        sol_event_id: int | None = None
        modo = "olvido"
        tipo_norm = ""
        fecha_orig_str: str | None = None
        hora_orig_str: str | None = None

        if raw_event_id:
            modo = "correccion"
            sol_event_id = _parsear_entero_positivo(raw_event_id)
            if sol_event_id is None:
                return renderizar_error(
                    "Solicitud no válida",
                    "El identificador de marcaje indicado no es válido.",
                    400,
                )
            marcaje = repositorio_marcajes.obtener_por_id(sol_event_id)
            if marcaje is None or marcaje.m_emp != usuario.emp_num:
                return renderizar_error(
                    "Marcaje no encontrado",
                    "El marcaje indicado no existe o no te pertenece.",
                    404,
                )
            dt_orig = marcaje.m_time.astimezone(zona)
            tipo_norm = marcaje.m_type
            fecha_orig_str = dt_orig.date().isoformat()
            hora_orig_str = dt_orig.strftime("%H:%M:%S")
        else:
            try:
                tipo_norm = normalizar_m_type(raw_eventtype)
            except ValueError:
                tipo_norm = ""
            if tipo_norm not in TIPOS_MARCAJE_MVP:
                return renderizar_error(
                    "Solicitud no válida",
                    "El tipo de marcaje indicado no es válido.",
                    400,
                )

        def _render_error_form(
            mensaje: str,
            codigo: int,
            *,
            opciones_horario: list[dict[str, str]] | None = None,
            bloqueada: bool = False,
            solicitud_existente: SolicitudMarcaje | None = None,
        ) -> tuple[str, int]:
            return (
                render_template(
                    "solicitud_form.html",
                    modo=modo,
                    error=mensaje,
                    tipo=tipo_norm,
                    zona_nombre=zona_nombre,
                    sol_event_id=sol_event_id,
                    fecha_original_local=fecha_orig_str,
                    hora_original_local=hora_orig_str,
                    fecha_local=raw_fecha,
                    hora_local=raw_hora,
                    opciones_horario=opciones_horario or [],
                    desambiguacion_horario=raw_desamb,
                    sol_description=raw_desc,
                    max_longitud_motivo=MAX_LONGITUD_SOL_DESCRIPTION,
                    bloqueada=bloqueada,
                    solicitud_existente=(
                        _serializar_solicitud_resumen(
                            solicitud_existente,
                            zona,
                        )
                        if solicitud_existente is not None
                        else None
                    ),
                    mostrar_sidebar=True,
                ),
                codigo,
            )

        fecha_local = _parsear_fecha_iso(raw_fecha)
        if fecha_local is None:
            return _render_error_form(
                "La fecha local propuesta no es válida.",
                400,
            )

        hora_local = _parsear_hora_local(raw_hora)
        if hora_local is None:
            return _render_error_form(
                "La hora local propuesta no es válida.",
                400,
            )

        newtime_utc, opciones_dst, error_dst = _resolver_local_a_utc(
            fecha_local,
            hora_local,
            zona,
            raw_desamb or None,
        )
        if error_dst is not None or newtime_utc is None:
            return _render_error_form(
                error_dst or "La hora local indicada no es válida.",
                400,
                opciones_horario=opciones_dst,
            )

        try:
            resultado = solicitar_correccion.ejecutar(
                actor_emp_num=usuario.emp_num,
                sol_newtime=newtime_utc,
                sol_description=raw_desc,
                sol_event_id=sol_event_id,
                sol_eventtype=None if sol_event_id is not None else tipo_norm,
            )
        except ValueError as error:
            return _render_error_form(str(error), 400)
        except SolicitudDuplicadaError as error:
            existente = (
                repositorio_solicitudes.obtener_por_event_id(sol_event_id)
                if sol_event_id is not None
                else repositorio_solicitudes.obtener_olvido(
                    usuario.emp_num,
                    fecha_local,
                    tipo_norm,
                )
            )
            return _render_error_form(
                str(error),
                409,
                bloqueada=True,
                solicitud_existente=existente,
            )
        except SolicitudNoPermitidaError as error:
            return _render_error_form(str(error), 400)
        except PermisoDenegadoError:
            return renderizar_error(
                "Acceso denegado",
                "No tienes permisos para registrar esta solicitud.",
                403,
            )
        except AuditoriaSolicitudIncompletaError:
            flash(
                "La solicitud quedó registrada, pero no fue posible "
                "completar el registro de auditoría.",
                "warning",
            )
            return redirect(url_for("web.solicitudes_view"))
        except (AccionNoDisponibleError, ErrorPersistencia) as error:
            logger.error(
                "Error persistiendo solicitud (%s).",
                type(error).__name__,
            )
            return _render_error_form(_MSG_SERVICIO_REINTENTAR, 503)

        flash(
            f"Solicitud #{resultado.sol_ID} registrada correctamente.",
            "success",
        )
        return redirect(url_for("web.solicitudes_view"))

    @bp.route("/solicitudes/<int:sol_id>/aprobar", methods=["POST"])
    @requerir_supervisor
    def aprobar_solicitud_post(sol_id: int) -> Any:
        usuario = obtener_usuario_actual()
        assert usuario is not None
        destino_cola = f"{url_for('web.solicitudes_view')}#cola-equipo"

        try:
            resultado = aprobar_solicitud.ejecutar(
                actor_emp_num=usuario.emp_num,
                sol_ID=sol_id,
            )
        except SolicitudNoEncontradaError:
            return renderizar_error(
                "Solicitud no encontrada",
                "La solicitud indicada no existe.",
                404,
            )
        except PermisoDenegadoError:
            return renderizar_error(
                "Acceso denegado",
                "No tienes permisos para aprobar esta solicitud.",
                403,
            )
        except SolicitudYaDecididaError as error:
            flash(str(error), "warning")
            return redirect(destino_cola)
        except (
            ConflictoSecuenciaSolicitudError,
            SolicitudNoPermitidaError,
            ValueError,
        ) as error:
            flash(str(error), "error")
            return redirect(destino_cola)
        except AuditoriaSolicitudIncompletaError:
            flash(
                "La solicitud fue aprobada, pero no fue posible completar "
                "el registro de auditoría.",
                "warning",
            )
            return redirect(destino_cola)
        except (AccionNoDisponibleError, ErrorPersistencia) as error:
            logger.error(
                "Error aprobando solicitud (%s).",
                type(error).__name__,
            )
            flash(_MSG_SERVICIO_REINTENTAR, "error")
            return redirect(destino_cola)

        flash(
            f"Solicitud #{resultado.sol_ID} aprobada correctamente.",
            "success",
        )
        return redirect(destino_cola)

    @bp.route("/solicitudes/<int:sol_id>/rechazar", methods=["POST"])
    @requerir_supervisor
    def rechazar_solicitud_post(sol_id: int) -> Any:
        usuario = obtener_usuario_actual()
        assert usuario is not None
        destino_cola = f"{url_for('web.solicitudes_view')}#cola-equipo"

        try:
            resultado = rechazar_solicitud.ejecutar(
                actor_emp_num=usuario.emp_num,
                sol_ID=sol_id,
            )
        except SolicitudNoEncontradaError:
            return renderizar_error(
                "Solicitud no encontrada",
                "La solicitud indicada no existe.",
                404,
            )
        except PermisoDenegadoError:
            return renderizar_error(
                "Acceso denegado",
                "No tienes permisos para rechazar esta solicitud.",
                403,
            )
        except SolicitudYaDecididaError as error:
            flash(str(error), "warning")
            return redirect(destino_cola)
        except (SolicitudNoPermitidaError, ValueError) as error:
            flash(str(error), "error")
            return redirect(destino_cola)
        except AuditoriaSolicitudIncompletaError:
            flash(
                "La solicitud fue rechazada, pero no fue posible completar "
                "el registro de auditoría.",
                "warning",
            )
            return redirect(destino_cola)
        except (AccionNoDisponibleError, ErrorPersistencia) as error:
            logger.error(
                "Error rechazando solicitud (%s).",
                type(error).__name__,
            )
            flash(_MSG_SERVICIO_REINTENTAR, "error")
            return redirect(destino_cola)

        flash(
            f"Solicitud #{resultado.sol_ID} rechazada correctamente.",
            "success",
        )
        return redirect(destino_cola)

    return bp