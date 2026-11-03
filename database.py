import os
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker, declarative_base

# Render nos dará una URL de base de datos cuando la creemos en su página.
# Si no la encuentra, usará una de memoria por defecto para que no explote el código.
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

# Si la URL viene de Render (postgres://), SQLAlchemy exige que empiece con postgresql+asyncpg://
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+asyncpg://", 1)

# Motor asíncrono para que no se tranque el servidor mientras recibe datos a 30Hz
engine = create_async_engine(DATABASE_URL, echo=False)

# Creador de sesiones para interactuar con la base de datos
SessionLocal = sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False
)

Base = declarative_base()

# Función para inyectar la base de datos en nuestras rutas
async def get_db():
    async with SessionLocal() as session:
        yield session