import math
import sys

try:
    import pygame
except ModuleNotFoundError as exc:
    if exc.name != "pygame":
        raise
    raise SystemExit(
        "pygame non e installato. In VS Code seleziona l'interprete "
        ".venv\\Scripts\\python.exe e premi di nuovo Start."
    ) from exc


def main():
    # Inizializzazione Pygame
    pygame.init()

    WIDTH, HEIGHT = 800, 600
    try:
        screen = pygame.display.set_mode((WIDTH, HEIGHT))
    except pygame.error as exc:
        raise SystemExit(
            "Errore: impossibile creare la finestra di pygame. Controlla che il sistema supporti un display grafico."
        ) from exc

    pygame.display.set_caption("Cubo 3D che gira in Python")
    clock = pygame.time.Clock()

    # Vertici del cubo 3D (x, y, z)
    vertices = [
        [-1, -1, -1],
        [1, -1, -1],
        [1, 1, -1],
        [-1, 1, -1],
        [-1, -1, 1],
        [1, -1, 1],
        [1, 1, 1],
        [-1, 1, 1],
    ]

    # Connessioni tra i vertici (spigoli del cubo)
    edges = [
        (0, 1),
        (1, 2),
        (2, 3),
        (3, 0),
        (4, 5),
        (5, 6),
        (6, 7),
        (7, 4),
        (0, 4),
        (1, 5),
        (2, 6),
        (3, 7),
    ]

    angle_x, angle_y, angle_z = 0, 0, 0

    running = True
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False

        screen.fill((30, 30, 30))

        # Incrementa gli angoli per la rotazione
        angle_x += 0.02
        angle_y += 0.015
        angle_z += 0.01

        projected_points = []

        for v in vertices:
            x, y, z = v[0], v[1], v[2]

            # Rotazione sull'asse X
            y, z = (
                y * math.cos(angle_x) - z * math.sin(angle_x),
                y * math.sin(angle_x) + z * math.cos(angle_x),
            )

            # Rotazione sull'asse Y
            x, z = (
                x * math.cos(angle_y) + z * math.sin(angle_y),
                -x * math.sin(angle_y) + z * math.cos(angle_y),
            )

            # Rotazione sull'asse Z
            x, y = (
                x * math.cos(angle_z) - y * math.sin(angle_z),
                x * math.sin(angle_z) + y * math.cos(angle_z),
            )

            # Prospettiva semplice per proiettare 3D su 2D
            focal_length = 400
            factor = focal_length / (focal_length + z * 3)
            x_2d = int(x * factor * 100 + WIDTH / 2)
            y_2d = int(y * factor * 100 + HEIGHT / 2)

            projected_points.append((x_2d, y_2d))

        # Disegna gli spigoli del cubo
        for edge in edges:
            p1 = projected_points[edge[0]]
            p2 = projected_points[edge[1]]
            pygame.draw.line(screen, (0, 255, 128), p1, p2, 2)

        # Disegna i vertici
        for point in projected_points:
            pygame.draw.circle(screen, (255, 255, 255), point, 4)

        pygame.display.flip()
        clock.tick(60)

    pygame.quit()
    sys.exit()


if __name__ == "__main__":
    main()
