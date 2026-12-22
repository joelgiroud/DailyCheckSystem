"""
Sección: Punto de entrada ejecutable del proyecto.

La creación y composición de la aplicación se delegan a create_app()
para evitar que este módulo conozca la configuración, los repositorios
o los casos de uso concretos.
"""

from src.bootstrap import create_app

app = create_app()


if __name__ == "__main__":
    # El servidor integrado de Flask es apropiado para desarrollo local.
    # No debe utilizarse como servidor de producción.
    app.run(
        debug=bool(app.config.get("DEBUG", False)),
        port=4000,
    )