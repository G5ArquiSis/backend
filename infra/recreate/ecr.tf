resource "aws_ecr_repository" "servicio" {
  for_each             = toset(["energyshark-master", "energyshark-connector"])
  name                 = each.key
  image_tag_mutability = "MUTABLE" # el deploy publica <sha> y latest

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "servicio" {
  for_each   = aws_ecr_repository.servicio
  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Conservar las ultimas 10 imagenes"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 10
      }
      action = { type = "expire" }
    }]
  })
}
