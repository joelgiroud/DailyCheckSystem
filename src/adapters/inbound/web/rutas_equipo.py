"""
Blueprint web de gestión de equipo, alta de cuentas y dashboard (Commit C11).

Agrupa las vistas y acciones HTTP bajo el blueprint 'web_equipo', registrado
en bootstrap.py antes de 'web' para garantizar que su verificación CSRF en
before_app_request corra antes de la revalidación de sesión en caliente.
"""

import calendar
from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from typing import Any

from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)

from src.adapters.inbound.web.seguridad import (
    exigir_gestion_sobre,
    obtener_usuario_actual,
    renderizar_error,
    requerir_sesion,
    requerir_supervisor,
    validar_csrf_peticion_actual,
)
from src.application.exceptions import (
    AccionNoDisponibleError,
    AuditoriaIncompletaError,
    AuditoriaMarcajeIncompletaError,
    CuentaNoPermitidaError,
    EmpleadoNoEncontradoError,
    ErrorPersistencia,
    MarcajeDuplicadoRecienteError,
    MarcajeNoPermitidoError,
    PermisoDenegadoError,
    SecuenciaMarcajeInvalidaError,
    UsuarioEmpleadoDuplicadoError,
    UsuarioNombreDuplicadoError,
)
from src.application.ports.identidad import RepositorioUsuarios
from src.application.ports.solicitudes_marcaje import (
    RepositorioSolicitudesMarcaje,
)
from src.application.use_cases.autorizacion import AutorizacionJerarquia
from src.application.use_cases.crear_cuenta import CrearCuenta
from src.application.use_cases.proyeccion_marcajes import (
    ORIGEN_CORRECCION_APROBADA,
    ORIGEN_OLVIDO_APROBADO,
    ProyectorEventosJornada,
)
from src.application.use_cases.registrar_marcaje import RegistrarMarcaje
from src.application.use_cases.resultados import (
    MAX_LONGITUD_PASSWORD_PLANA,
    MIN_LONGITUD_PASSWORD_PLANA,
)
from src.domain.identidad import EmpleadoRegistro
from src.domain.jornada import (
    CalculadorJornada,
    EstadoAsistencia,
    EstadoDiaMarcaje,
    EventoJornada,
    JornadaDiaria,
    ResumenPeriodo,
    determinar_estado_dia,
    rango_utc_para_fecha,
    rango_utc_para_fechas,
)
from src.domain.marcaje import TIPO_ENTRADA, TIPO_SALIDA
from src.domain.normalizadores import normalizar_emp_num

_ANIO_MIN = 2000
_ANIO_MAX = 2100

_MESES: tuple[tuple[int, str], ...] = (
    (1, "Enero"),
    (2, "Febrero"),
    (3, "Marzo"),
    (4, "Abril"),
    (5, "Mayo"),
    (6, "Junio"),
    (7, "Julio"),
    (8, "Agosto"),
    (9, "Septiembre"),
    (10, "Octubre"),
    (11, "Noviembre"),
    (12, "Diciembre"),
)

_ORIGENES_AJUSTE: frozenset[str] = frozenset(
    {
        ORIGEN_CORRECCION_APROBADA,
        ORIGEN_OLVIDO_APROBADO,
    }
)

_ETIQUETAS_ORIGEN: dict[str, str] = {
    "marcaje": "Registro original",
    ORIGEN_CORRECCION_APROBADA: "Corrección aprobada",
    ORIGEN_OLVIDO_APROBADO: "Olvido aprobado",
}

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

_TIPOS_MARCAJE_DASHBOARD: frozenset[str] = frozenset(
    {
        "",
        "PUNTUAL",
        "RETARDO",
        "FALTA",
        "SIN_ENTRADA",
        "CORREGIDO",
    }
)


def _nombre_completo(empleado: EmpleadoRegistro) -> str:
    return f"{empleado.emp_fname} {empleado.emp_lname}".strip()


def _resumen_empleado(empleado: EmpleadoRegistro) -> dict[str, Any]:
    return {
        "emp_num": empleado.emp_num,
        "nombre": _nombre_completo(empleado),
        "emp_pos": empleado.emp_pos,
        "emp_reg": empleado.emp_reg,
        "is_active": empleado.is_active,
        "estado_empleado": "Activo" if empleado.is_active else "Inactivo",
    }


def _formatear_hora_local(
    instante_utc: datetime | None,
    zona: Any,
) -> str | None:
    if instante_utc is None:
        return None
    return instante_utc.astimezone(zona).strftime("%H:%M:%S")


def _formatear_duracion_hm(duracion: timedelta | None) -> str | None:
    if duracion is None:
        return None
    total_minutos = max(0, int(duracion.total_seconds() // 60))
    horas, minutos = divmod(total_minutos, 60)
    return f"{horas:02d}:{minutos:02d}"


def _etiqueta_origen_ajuste(origen: str | None) -> str:
    if origen == ORIGEN_CORRECCION_APROBADA:
        return "Corrección aprobada"
    if origen == ORIGEN_OLVIDO_APROBADO:
        return "Olvido aprobado"
    return ""


def _etiqueta_origen_evento(origen: str) -> str:
    return _ETIQUETAS_ORIGEN.get(origen, origen)


def _ajustes_en_dia(dia: JornadaDiaria) -> list[str]:
    etiquetas: list[str] = []
    for ev in dia.eventos:
        if ev.origen in _ORIGENES_AJUSTE:
            etiqueta = _ETIQUETAS_ORIGEN[ev.origen]
            if etiqueta not in etiquetas:
                etiquetas.append(etiqueta)
    return etiquetas


def _contar_ajustes_en_dia(dia: JornadaDiaria) -> int:
    return sum(1 for ev in dia.eventos if ev.origen in _ORIGENES_AJUSTE)


def _parsear_filtros_periodo(
    hoy_local: date,
    *,
    incluir_tipo_marcaje: bool = False,
) -> tuple[int, int, str, date, date, str, str | None]:
    """Valida query params anio, mes, quincena y opcionalmente tipo_marcaje."""
    invalido = False

    raw_anio = request.args.get("anio", "").strip()
    if raw_anio:
        try:
            anio_val = int(raw_anio)
            if not (_ANIO_MIN <= anio_val <= _ANIO_MAX):
                raise ValueError
        except ValueError:
            anio_val = hoy_local.year
            invalido = True
    else:
        anio_val = hoy_local.year

    raw_mes = request.args.get("mes", "").strip()
    if raw_mes:
        try:
            mes_val = int(raw_mes)
            if not (1 <= mes_val <= 12):
                raise ValueError
        except ValueError:
            mes_val = hoy_local.month
            invalido = True
    else:
        mes_val = hoy_local.month

    raw_quincena = request.args.get("quincena", "").strip()
    if raw_quincena in ("", "1", "2"):
        quincena_val = raw_quincena
    else:
        quincena_val = ""
        invalido = True

    tipo_marcaje_val = ""
    if incluir_tipo_marcaje:
        raw_tipo = request.args.get("tipo_marcaje", "").strip().upper()
        if raw_tipo in _TIPOS_MARCAJE_DASHBOARD:
            tipo_marcaje_val = raw_tipo
        else:
            tipo_marcaje_val = ""
            invalido = True

    ultimo_dia = calendar.monthrange(anio_val, mes_val)[1]
    if quincena_val == "1":
        desde = date(anio_val, mes_val, 1)
        hasta = date(anio_val, mes_val, 15)
    elif quincena_val == "2":
        desde = date(anio_val, mes_val, 16)
        hasta = date(anio_val, mes_val, ultimo_dia)
    else:
        desde = date(anio_val, mes_val, 1)
        hasta = date(anio_val, mes_val, ultimo_dia)

    aviso = (
        "Algunos filtros no eran válidos y se ajustaron al periodo disponible."
        if invalido
        else None
    )
    return anio_val, mes_val, quincena_val, desde, hasta, tipo_marcaje_val, aviso


def _coincide_tipo_dia(dia: JornadaDiaria, tipo_marcaje: str) -> bool:
    if not tipo_marcaje:
        return True
    if tipo_marcaje == "CORREGIDO":
        return bool(_ajustes_en_dia(dia))
    return dia.clasificacion.value.upper() == tipo_marcaje


def _construir_barras(
    resumen: dict[str, int],
    tipo_marcaje: str,
) -> tuple[list[dict[str, Any]], int]:
    catalogo: tuple[tuple[str, str, int], ...] = (
        ("PUNTUAL", "Puntuales", resumen["puntuales"]),
        ("RETARDO", "Retardos", resumen["retardos"]),
        ("FALTA", "Faltas", resumen["faltas"]),
        ("SIN_ENTRADA", "Sin entrada", resumen["sin_entrada"]),
        ("CORREGIDO", "Corregidos / Olvidos", resumen["corregidos"]),
    )
    if tipo_marcaje:
        barras = [
            {"etiqueta": etiqueta, "conteo": conteo}
            for clave, etiqueta, conteo in catalogo
            if clave == tipo_marcaje and conteo > 0
        ]
    else:
        barras = [
            {"etiqueta": etiqueta, "conteo": conteo}
            for _, etiqueta, conteo in catalogo
            if conteo > 0
        ]
    total = sum(int(barra["conteo"]) for barra in barras)
    return barras, total


def _construir_item_individual_dashboard(
    dia: JornadaDiaria,
    zona: Any,
) -> dict[str, Any]:
    ajustes = _ajustes_en_dia(dia)
    return {
        "fecha": dia.fecha.isoformat(),
        "entrada_local": _formatear_hora_local(dia.primera_entrada, zona),
        "salida_local": _formatear_hora_local(dia.ultima_salida, zona),
        "clasificacion": dia.clasificacion.value.upper(),
        "tiene_ajuste": bool(ajustes),
        "ajuste_etiqueta": ", ".join(ajustes),
    }


def _construir_resumen_dict(
    resumen: ResumenPeriodo,
    corregidos: int,
) -> dict[str, int]:
    return {
        "dias_habiles": resumen.dias_habiles,
        "puntuales": resumen.puntuales,
        "retardos": resumen.retardos,
        "faltas": resumen.faltas,
        "sin_entrada": resumen.sin_entrada,
        "no_laborables": resumen.no_laborables,
        "pendientes": resumen.pendientes,
        "incompletas": resumen.incompletas,
        "requieren_revision": resumen.requieren_revision,
        "corregidos": corregidos,
    }


def _normalizar_emp_param(emp_num: str) -> str | None:
    try:
        return normalizar_emp_num(emp_num)
    except ValueError:
        return None


def crear_blueprint_equipo(
    *,
    autorizacion: AutorizacionJerarquia,
    repositorio_usuarios: RepositorioUsuarios,
    repositorio_solicitudes: RepositorioSolicitudesMarcaje,
    proyector_eventos: ProyectorEventosJornada,
    registrar_marcaje: RegistrarMarcaje,
    crear_cuenta: CrearCuenta,
    calculador_jornada: CalculadorJornada,
) -> Blueprint:
    """Construye el blueprint 'web_equipo' con sus dependencias inyectadas."""
    bp = Blueprint("web_equipo", __name__)
    zona_nombre = calculador_jornada.regla.timezone
    zona = calculador_jornada.regla.zona

    def _hoy_local() -> date:
        return datetime.now(timezone.utc).astimezone(zona).date()

    @bp.before_app_request
    def _proteger_csrf_equipo() -> Any:
        # Se registra antes de 'web' en bootstrap.py para validar CSRF
        # antes de que 'web' revalide y potencialmente limpie la sesión.
        if request.method == "POST" and request.blueprint == "web_equipo":
            if not validar_csrf_peticion_actual():
                return renderizar_error(
                    "Solicitud no válida",
                    "Solicitud inválida o expirada. "
                    "Recarga la página e intenta nuevamente.",
                    403,
                )
        return None

    def _autorizar_o_error(
        emp_num: str,
    ) -> tuple[EmpleadoRegistro | None, EmpleadoRegistro | None, Any]:
        emp_norm = _normalizar_emp_param(emp_num)
        if emp_norm is None:
            return (
                None,
                None,
                renderizar_error(
                    "Empleado no encontrado",
                    "El empleado indicado no existe.",
                    404,
                ),
            )
        try:
            actor, objetivo = exigir_gestion_sobre(autorizacion, emp_norm)
        except EmpleadoNoEncontradoError:
            return (
                None,
                None,
                renderizar_error(
                    "Empleado no encontrado",
                    "El empleado indicado no existe.",
                    404,
                ),
            )
        except PermisoDenegadoError:
            return (
                None,
                None,
                renderizar_error(
                    "Acceso denegado",
                    "No tienes permisos para acceder a este recurso.",
                    403,
                ),
            )
        return actor, objetivo, None

    def _render_dashboard_individual(
        *,
        modo: str,
        emp_num_objetivo: str,
        objetivo_ctx: dict[str, Any] | None,
        reportes_ctx: list[dict[str, Any]],
        hoy_local: date,
    ) -> tuple[str, int]:
        (
            anio,
            mes,
            quincena,
            desde,
            hasta,
            tipo_marcaje,
            aviso_filtro,
        ) = _parsear_filtros_periodo(hoy_local, incluir_tipo_marcaje=True)

        desde_utc, hasta_utc = rango_utc_para_fechas(
            desde,
            hasta,
            calculador_jornada.regla,
        )
        eventos = proyector_eventos.obtener_eventos_dia(
            emp_num_objetivo,
            desde_utc,
            hasta_utc,
        )
        resumen_periodo = calculador_jornada.calcular_periodo(
            desde,
            hasta,
            eventos,
            fecha_referencia=hoy_local,
        )
        corregidos = repositorio_solicitudes.contar_aprobadas_en_rango(
            [emp_num_objetivo],
            desde_utc,
            hasta_utc,
        )
        resumen = _construir_resumen_dict(resumen_periodo, corregidos)
        barras_resumen, total_barras = _construir_barras(
            resumen,
            tipo_marcaje,
        )

        serie_q1: list[dict[str, Any]] = []
        serie_q2: list[dict[str, Any]] = []
        for dia in resumen_periodo.dias:
            if not _coincide_tipo_dia(dia, tipo_marcaje):
                continue
            item = _construir_item_individual_dashboard(dia, zona)
            if dia.fecha.day <= 15:
                serie_q1.append(item)
            else:
                serie_q2.append(item)

        total_duracion_hm = (
            _formatear_duracion_hm(resumen_periodo.total_duracion_bruta)
            or "00:00"
        )
        return (
            render_template(
                "dashboard.html",
                modo=modo,
                objetivo=objetivo_ctx,
                reportes_directos=reportes_ctx,
                desde=desde.isoformat(),
                hasta=hasta.isoformat(),
                zona_nombre=zona_nombre,
                aviso_filtro=aviso_filtro,
                anio=anio,
                mes=mes,
                meses=_MESES,
                quincena=quincena,
                tipo_marcaje=tipo_marcaje,
                resumen=resumen,
                total_duracion_hm=total_duracion_hm,
                barras_resumen=barras_resumen,
                total_barras=total_barras,
                serie_q1=serie_q1,
                serie_q2=serie_q2,
                resumen_equipo=[],
            ),
            200,
        )

    @bp.route("/equipo", methods=["GET"])
    @requerir_supervisor
    def equipo_view() -> Any:
        usuario = obtener_usuario_actual()
        assert usuario is not None

        hoy_local = _hoy_local()
        inicio_utc, fin_utc = rango_utc_para_fecha(hoy_local, zona_nombre)

        reportes = autorizacion.listar_reportes_directos(
            usuario.emp_num,
            solo_activos=False,
        )
        usuarios_por_emp = {
            cuenta.usr_empnum: cuenta
            for cuenta in repositorio_usuarios.listar()
        }

        empleados_ctx: list[dict[str, Any]] = []
        for emp in reportes:
            eventos_dia: Sequence[EventoJornada] = (
                proyector_eventos.obtener_eventos_dia(
                    emp.emp_num,
                    inicio_utc,
                    fin_utc,
                )
            )
            jornada_hoy = calculador_jornada.calcular_dia(
                hoy_local,
                eventos_dia,
                fecha_referencia=hoy_local,
            )
            estado_dia = jornada_hoy.estado_marcaje

            if estado_dia is EstadoDiaMarcaje.SIN_INICIO:
                siguiente_tipo: str | None = TIPO_ENTRADA
            elif estado_dia is EstadoDiaMarcaje.EN_JORNADA:
                siguiente_tipo = TIPO_SALIDA
            else:
                siguiente_tipo = None

            cuenta = usuarios_por_emp.get(emp.emp_num)
            puede_registrar = emp.is_active and siguiente_tipo is not None
            puede_crear_cuenta = emp.is_active and cuenta is None

            empleados_ctx.append(
                {
                    **_resumen_empleado(emp),
                    "estado_cuenta": (
                        "Con cuenta" if cuenta is not None else "Sin cuenta"
                    ),
                    "usr_name": cuenta.usr_name if cuenta is not None else None,
                    "estado_dia_etiqueta": _ETIQUETAS_ESTADO_DIA[estado_dia],
                    "primera_entrada_local": _formatear_hora_local(
                        jornada_hoy.primera_entrada,
                        zona,
                    ),
                    "ultima_salida_local": _formatear_hora_local(
                        jornada_hoy.ultima_salida,
                        zona,
                    ),
                    "url_asistencias": url_for(
                        "web_equipo.equipo_asistencias_view",
                        emp_num=emp.emp_num,
                    ),
                    "url_dashboard": url_for(
                        "web_equipo.dashboard_equipo_view",
                        emp_num=emp.emp_num,
                    ),
                    "puede_registrar": puede_registrar,
                    "siguiente_tipo": siguiente_tipo,
                    "puede_crear_cuenta": puede_crear_cuenta,
                    "url_crear_cuenta": (
                        url_for(
                            "web_equipo.crear_cuenta_get",
                            emp_num=emp.emp_num,
                        )
                        if puede_crear_cuenta
                        else None
                    ),
                }
            )

        return render_template(
            "equipo.html",
            fecha_local=hoy_local.isoformat(),
            zona_nombre=zona_nombre,
            empleados=empleados_ctx,
        )

    @bp.route("/equipo/<emp_num>/marcajes", methods=["POST"])
    @requerir_supervisor
    def registrar_marcaje_equipo_post(emp_num: str) -> Any:
        actor, objetivo, error_resp = _autorizar_o_error(emp_num)
        if error_resp is not None or actor is None or objetivo is None:
            return error_resp

        if not objetivo.is_active:
            flash(
                "No se pueden registrar marcajes para un empleado inactivo.",
                "error",
            )
            return redirect(url_for("web_equipo.equipo_view"))

        hoy_local = _hoy_local()
        inicio_utc, fin_utc = rango_utc_para_fecha(hoy_local, zona_nombre)
        eventos_dia = proyector_eventos.obtener_eventos_dia(
            objetivo.emp_num,
            inicio_utc,
            fin_utc,
        )
        estado_dia = determinar_estado_dia(eventos_dia)

        if estado_dia is EstadoDiaMarcaje.SIN_INICIO:
            siguiente_tipo = TIPO_ENTRADA
        elif estado_dia is EstadoDiaMarcaje.EN_JORNADA:
            siguiente_tipo = TIPO_SALIDA
        elif estado_dia is EstadoDiaMarcaje.COMPLETO:
            flash(
                f"La jornada de hoy de {objetivo.emp_num} ya está completa; "
                "no se permiten más marcajes.",
                "warning",
            )
            return redirect(url_for("web_equipo.equipo_view"))
        else:
            flash(
                f"El registro del día de {objetivo.emp_num} presenta una "
                "inconsistencia y requiere revisión.",
                "error",
            )
            return redirect(url_for("web_equipo.equipo_view"))

        try:
            resultado = registrar_marcaje.ejecutar(
                actor_emp_num=actor.emp_num,
                target_emp_num=objetivo.emp_num,
                m_type=siguiente_tipo,
            )
        except MarcajeDuplicadoRecienteError as error:
            flash(str(error), "warning")
            return redirect(url_for("web_equipo.equipo_view"))
        except SecuenciaMarcajeInvalidaError as error:
            flash(str(error), "warning")
            return redirect(url_for("web_equipo.equipo_view"))
        except MarcajeNoPermitidoError as error:
            flash(str(error), "error")
            return redirect(url_for("web_equipo.equipo_view"))
        except PermisoDenegadoError:
            return renderizar_error(
                "Acceso denegado",
                "No tienes permisos para registrar marcajes para este empleado.",
                403,
            )
        except EmpleadoNoEncontradoError:
            return renderizar_error(
                "Empleado no encontrado",
                "El empleado indicado no existe.",
                404,
            )
        except AuditoriaMarcajeIncompletaError:
            flash(
                "El marcaje quedó registrado, pero no fue posible completar "
                "el registro de auditoría.",
                "warning",
            )
            return redirect(url_for("web_equipo.equipo_view"))
        except (AccionNoDisponibleError, ErrorPersistencia):
            flash(
                "Servicio temporalmente no disponible. Intenta nuevamente.",
                "error",
            )
            return redirect(url_for("web_equipo.equipo_view"))

        hora_local = resultado.m_time.astimezone(zona).strftime("%H:%M:%S")
        flash(
            f"Marcaje registrado ({resultado.m_type}) para "
            f"{objetivo.emp_num} a las {hora_local}.",
            "success",
        )
        return redirect(url_for("web_equipo.equipo_view"))

    @bp.route("/equipo/<emp_num>/asistencias", methods=["GET"])
    @requerir_supervisor
    def equipo_asistencias_view(emp_num: str) -> Any:
        _, objetivo, error_resp = _autorizar_o_error(emp_num)
        if error_resp is not None or objetivo is None:
            return error_resp

        hoy_local = _hoy_local()
        (
            anio,
            mes,
            quincena,
            desde,
            hasta,
            _,
            aviso_filtro,
        ) = _parsear_filtros_periodo(hoy_local)

        desde_utc, hasta_utc = rango_utc_para_fechas(
            desde,
            hasta,
            calculador_jornada.regla,
        )
        eventos = proyector_eventos.obtener_eventos_dia(
            objetivo.emp_num,
            desde_utc,
            hasta_utc,
        )
        resumen = calculador_jornada.calcular_periodo(
            desde,
            hasta,
            eventos,
            fecha_referencia=hoy_local,
        )

        dias_ctx: list[dict[str, Any]] = []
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
            dias_ctx.append(
                {
                    "fecha": dia.fecha.isoformat(),
                    "entrada_local": _formatear_hora_local(
                        dia.primera_entrada,
                        zona,
                    ),
                    "entrada_origen_etiqueta": _etiqueta_origen_ajuste(
                        primer_ev_entrada.origen
                        if primer_ev_entrada is not None
                        else None
                    ),
                    "salida_local": _formatear_hora_local(
                        dia.ultima_salida,
                        zona,
                    ),
                    "salida_origen_etiqueta": _etiqueta_origen_ajuste(
                        ultimo_ev_salida.origen
                        if ultimo_ev_salida is not None
                        else None
                    ),
                    "duracion_bruta": _formatear_duracion_hm(
                        dia.duracion_bruta
                    ),
                    "clasificacion": dia.clasificacion.value.upper(),
                    "estado_marcaje": _ETIQUETAS_ESTADO_DIA_CORTO[
                        dia.estado_marcaje
                    ],
                    "incompleta": (
                        dia.estado_marcaje is EstadoDiaMarcaje.EN_JORNADA
                    ),
                    "requiere_revision": dia.requiere_revision,
                    "eventos": [
                        {
                            "tipo": ev.m_type,
                            "hora_local": _formatear_hora_local(
                                ev.m_time,
                                zona,
                            ),
                            "origen_etiqueta": _etiqueta_origen_evento(
                                ev.origen
                            ),
                        }
                        for ev in dia.eventos
                    ],
                }
            )

        total_duracion_hm = (
            _formatear_duracion_hm(resumen.total_duracion_bruta) or "00:00"
        )
        return render_template(
            "equipo_asistencias.html",
            objetivo=_resumen_empleado(objetivo),
            desde=desde.isoformat(),
            hasta=hasta.isoformat(),
            zona_nombre=zona_nombre,
            aviso_filtro=aviso_filtro,
            anio=anio,
            mes=mes,
            meses=_MESES,
            quincena=quincena,
            resumen=resumen,
            total_duracion_hm=total_duracion_hm,
            dias=dias_ctx,
        )

    @bp.route("/equipo/<emp_num>/cuenta/nueva", methods=["GET"])
    @requerir_supervisor
    def crear_cuenta_get(emp_num: str) -> Any:
        _, objetivo, error_resp = _autorizar_o_error(emp_num)
        if error_resp is not None or objetivo is None:
            return error_resp

        if not objetivo.is_active:
            flash(
                "No se puede crear una cuenta para un empleado inactivo.",
                "error",
            )
            return redirect(url_for("web_equipo.equipo_view"))

        if (
            repositorio_usuarios.obtener_por_emp_num(objetivo.emp_num)
            is not None
        ):
            flash("El empleado ya posee una cuenta registrada.", "warning")
            return redirect(url_for("web_equipo.equipo_view"))

        return render_template(
            "crear_cuenta.html",
            objetivo=_resumen_empleado(objetivo),
            error=None,
            usr_name="",
            min_password=MIN_LONGITUD_PASSWORD_PLANA,
            max_password=MAX_LONGITUD_PASSWORD_PLANA,
        )

    @bp.route("/equipo/<emp_num>/cuenta", methods=["POST"])
    @requerir_supervisor
    def crear_cuenta_post(emp_num: str) -> Any:
        actor, objetivo, error_resp = _autorizar_o_error(emp_num)
        if error_resp is not None or actor is None or objetivo is None:
            return error_resp

        if not objetivo.is_active:
            flash(
                "No se puede crear una cuenta para un empleado inactivo.",
                "error",
            )
            return redirect(url_for("web_equipo.equipo_view"))

        if (
            repositorio_usuarios.obtener_por_emp_num(objetivo.emp_num)
            is not None
        ):
            flash("El empleado ya posee una cuenta registrada.", "warning")
            return redirect(url_for("web_equipo.equipo_view"))

        usr_name_raw = request.form.get("usr_name", "")
        password = request.form.get("password", "")
        password_confirm = request.form.get("password_confirm", "")
        objetivo_ctx = _resumen_empleado(objetivo)

        def _render_form_error(
            mensaje: str,
            codigo: int,
        ) -> tuple[str, int]:
            return (
                render_template(
                    "crear_cuenta.html",
                    objetivo=objetivo_ctx,
                    error=mensaje,
                    usr_name=usr_name_raw,
                    min_password=MIN_LONGITUD_PASSWORD_PLANA,
                    max_password=MAX_LONGITUD_PASSWORD_PLANA,
                ),
                codigo,
            )

        if password != password_confirm:
            return _render_form_error("Las contraseñas no coinciden.", 400)

        try:
            resultado = crear_cuenta.ejecutar(
                actor.emp_num,
                objetivo.emp_num,
                usr_name_raw,
                password,
            )
        except ValueError as error:
            return _render_form_error(str(error), 400)
        except (UsuarioNombreDuplicadoError, UsuarioEmpleadoDuplicadoError) as error:
            return _render_form_error(str(error), 409)
        except CuentaNoPermitidaError as error:
            return _render_form_error(str(error), 400)
        except PermisoDenegadoError:
            return renderizar_error(
                "Acceso denegado",
                "No tienes permisos para crear una cuenta a este empleado.",
                403,
            )
        except EmpleadoNoEncontradoError:
            return renderizar_error(
                "Empleado no encontrado",
                "El empleado indicado no existe.",
                404,
            )
        except AuditoriaIncompletaError:
            flash(
                "La cuenta fue creada, pero no fue posible completar el "
                "registro de auditoría.",
                "warning",
            )
            return redirect(url_for("web_equipo.equipo_view"))
        except (AccionNoDisponibleError, ErrorPersistencia):
            return _render_form_error(
                "Servicio temporalmente no disponible. Intenta nuevamente.",
                503,
            )

        flash(
            f"Cuenta '{resultado.usr_name}' creada para {objetivo.emp_num}.",
            "success",
        )
        return redirect(url_for("web_equipo.equipo_view"))

    @bp.route("/dashboard", methods=["GET"])
    @requerir_sesion
    def dashboard_propio_view() -> Any:
        usuario = obtener_usuario_actual()
        assert usuario is not None
        return _render_dashboard_individual(
            modo="propio",
            emp_num_objetivo=usuario.emp_num,
            objetivo_ctx=None,
            reportes_ctx=[],
            hoy_local=_hoy_local(),
        )

    @bp.route("/equipo/dashboard", methods=["GET"])
    @requerir_supervisor
    def dashboard_equipo_view() -> Any:
        usuario = obtener_usuario_actual()
        assert usuario is not None

        hoy_local = _hoy_local()
        reportes = autorizacion.listar_reportes_directos(
            usuario.emp_num,
            solo_activos=False,
        )
        reportes_ctx = [_resumen_empleado(emp) for emp in reportes]

        raw_emp_num = request.args.get("emp_num", "").strip()
        if raw_emp_num:
            _, objetivo, error_resp = _autorizar_o_error(raw_emp_num)
            if error_resp is not None or objetivo is None:
                return error_resp
            return _render_dashboard_individual(
                modo="equipo",
                emp_num_objetivo=objetivo.emp_num,
                objetivo_ctx=_resumen_empleado(objetivo),
                reportes_ctx=reportes_ctx,
                hoy_local=hoy_local,
            )

        (
            anio,
            mes,
            quincena,
            desde,
            hasta,
            tipo_marcaje,
            aviso_filtro,
        ) = _parsear_filtros_periodo(hoy_local, incluir_tipo_marcaje=True)
        desde_utc, hasta_utc = rango_utc_para_fechas(
            desde,
            hasta,
            calculador_jornada.regla,
        )

        totales: dict[str, int] = {
            "dias_habiles": 0,
            "puntuales": 0,
            "retardos": 0,
            "faltas": 0,
            "sin_entrada": 0,
            "no_laborables": 0,
            "pendientes": 0,
            "incompletas": 0,
            "requieren_revision": 0,
            "corregidos": 0,
        }
        total_duracion = timedelta()
        agregado_por_fecha: dict[date, dict[str, int]] = {}
        resumen_equipo: list[dict[str, Any]] = []

        for emp in reportes:
            eventos = proyector_eventos.obtener_eventos_dia(
                emp.emp_num,
                desde_utc,
                hasta_utc,
            )
            resumen_emp = calculador_jornada.calcular_periodo(
                desde,
                hasta,
                eventos,
                fecha_referencia=hoy_local,
            )
            corregidos_emp = repositorio_solicitudes.contar_aprobadas_en_rango(
                [emp.emp_num],
                desde_utc,
                hasta_utc,
            )

            totales["dias_habiles"] += resumen_emp.dias_habiles
            totales["puntuales"] += resumen_emp.puntuales
            totales["retardos"] += resumen_emp.retardos
            totales["faltas"] += resumen_emp.faltas
            totales["sin_entrada"] += resumen_emp.sin_entrada
            totales["no_laborables"] += resumen_emp.no_laborables
            totales["pendientes"] += resumen_emp.pendientes
            totales["incompletas"] += resumen_emp.incompletas
            totales["requieren_revision"] += resumen_emp.requieren_revision
            totales["corregidos"] += corregidos_emp
            total_duracion += resumen_emp.total_duracion_bruta

            for dia in resumen_emp.dias:
                cubeta = agregado_por_fecha.setdefault(
                    dia.fecha,
                    {
                        "puntuales": 0,
                        "retardos": 0,
                        "faltas": 0,
                        "sin_entrada": 0,
                        "corregidos": 0,
                    },
                )
                if dia.clasificacion is EstadoAsistencia.PUNTUAL:
                    cubeta["puntuales"] += 1
                elif dia.clasificacion is EstadoAsistencia.RETARDO:
                    cubeta["retardos"] += 1
                elif dia.clasificacion is EstadoAsistencia.FALTA:
                    cubeta["faltas"] += 1
                elif dia.clasificacion is EstadoAsistencia.SIN_ENTRADA:
                    cubeta["sin_entrada"] += 1
                cubeta["corregidos"] += _contar_ajustes_en_dia(dia)

            resumen_equipo.append(
                {
                    "emp_num": emp.emp_num,
                    "nombre": _nombre_completo(emp),
                    "estado_empleado": "Activo" if emp.is_active else "Inactivo",
                    "puntuales": resumen_emp.puntuales,
                    "retardos": resumen_emp.retardos,
                    "faltas": resumen_emp.faltas,
                    "corregidos": corregidos_emp,
                    "requieren_revision": resumen_emp.requieren_revision,
                    "url_dashboard": url_for(
                        "web_equipo.dashboard_equipo_view",
                        emp_num=emp.emp_num,
                    ),
                    "url_asistencias": url_for(
                        "web_equipo.equipo_asistencias_view",
                        emp_num=emp.emp_num,
                    ),
                }
            )

        max_escala = max(
            (
                c["puntuales"] + c["retardos"]
                for c in agregado_por_fecha.values()
            ),
            default=1,
        )
        max_escala = max(1, max_escala)

        serie_q1: list[dict[str, Any]] = []
        serie_q2: list[dict[str, Any]] = []
        for fecha_dia in sorted(agregado_por_fecha):
            cubeta = agregado_por_fecha[fecha_dia]
            if tipo_marcaje == "PUNTUAL" and cubeta["puntuales"] == 0:
                continue
            if tipo_marcaje == "RETARDO" and cubeta["retardos"] == 0:
                continue
            if tipo_marcaje == "FALTA" and cubeta["faltas"] == 0:
                continue
            if tipo_marcaje == "SIN_ENTRADA" and cubeta["sin_entrada"] == 0:
                continue
            if tipo_marcaje == "CORREGIDO" and cubeta["corregidos"] == 0:
                continue

            item = {
                "fecha": fecha_dia.isoformat(),
                "puntuales": cubeta["puntuales"],
                "retardos": cubeta["retardos"],
                "faltas": cubeta["faltas"],
                "corregidos": cubeta["corregidos"],
                "max_escala": max_escala,
            }
            if fecha_dia.day <= 15:
                serie_q1.append(item)
            else:
                serie_q2.append(item)

        barras_resumen, total_barras = _construir_barras(
            totales,
            tipo_marcaje,
        )
        total_duracion_hm = _formatear_duracion_hm(total_duracion) or "00:00"

        return render_template(
            "dashboard.html",
            modo="equipo",
            objetivo=None,
            reportes_directos=reportes_ctx,
            desde=desde.isoformat(),
            hasta=hasta.isoformat(),
            zona_nombre=zona_nombre,
            aviso_filtro=aviso_filtro,
            anio=anio,
            mes=mes,
            meses=_MESES,
            quincena=quincena,
            tipo_marcaje=tipo_marcaje,
            resumen=totales,
            total_duracion_hm=total_duracion_hm,
            barras_resumen=barras_resumen,
            total_barras=total_barras,
            serie_q1=serie_q1,
            serie_q2=serie_q2,
            resumen_equipo=resumen_equipo,
        )

    return bp