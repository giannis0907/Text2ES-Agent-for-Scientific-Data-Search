下面是将你这个 **SIGMOD/VLDB 风格图的 prompt** 完整转化成一份**可直接用于开发的半形式化数据结构说明文档（Data Model Specification）**。

风格是：**介于论文定义 + 工程文档之间**，既能写 paper，也能指导实现。

---

# **📄 Template-Driven Scientific Data Platform**

## **Formal Data Model Specification (Development Reference)**

---

## **1. Global Model Overview**

We define the platform as a **template-driven semi-structured data system**, where all data records are organized under datasets and governed by templates.

### **1.1 Dataset as a Set**

\mathcal{D} = \{ r_1, r_2, \dots, r_n \}

- Each r \in \mathcal{D} is a **Data Record Instance**
- Dataset is a **logical container**, not a physical storage unit

---

## **2. Core Entity Definitions**

---

## **2.1 Dataset**

### **Definition**

A Dataset is a collection of data record instances.

### **Structure**

```
Dataset {
    dataset_id : DatasetID
}
```

### **Semantics**

- Logical container
- No direct ownership of files or metadata

### **Cardinality**

```
Dataset (1) ─── (N) DataRecord
```

---

## **2.2 Data Record Instance**

### **Definition**

A Data Record Instance is the **atomic unit of data organization**, representing one scientific record.

r \in \mathcal{D}

---

### **Structure**

```
DataRecord {
    key        : Tuple<UserID, TemplateID, ProjectID, SubjectID, int, int>
    dataset_id : DatasetID
    metas      : List<Meta>
}
```

---

### **Key Semantics (Critical)**

The `key` field encodes **multi-dimensional identity**:

| **Position** | **Meaning** | **Type**   |
| ------------ | ----------- | ---------- |
| key[0]       | UserID      | UserID     |
| key[1]       | TemplateID  | TemplateID |
| key[2]       | ProjectID   | ProjectID  |
| key[3]       | SubjectID   | SubjectID  |
| key[4]       | flag1       | int        |
| key[5]       | flag2       | int        |

Formal projection:

\pi_0(key) = UserID  
\pi_1(key) = TemplateID  
\pi_2(key) = ProjectID  
\pi_3(key) = SubjectID

---

### **Semantics**

- One record corresponds to one **(user, template, project, subject)** combination
- `metas` holds **versioned or multiple metadata objects**

---

### **Cardinality**

```
DataRecord (1) ─── (N) Meta
```

---

## **2.3 Meta Object**

### **Definition**

A Meta object encapsulates **both descriptive metadata and actual scientific data content**, along with file attachments.

m \in r.metas

---

### **Structure**

```
Meta {
    id           : string
    title        : string
    doi          : string?          // nullable
    abstract     : string
    keywords     : List<string>
    contributor  : string
    source       : string
    method       : string
    reviewer     : UserID
    public_date  : datetime

    content      : StructuredData   // Schema(T)
    files        : List<File>
}
```

---

### **Semantics**

Meta is a **composite object** containing:

- Descriptive metadata (paper-like fields)
- Structured scientific data (`content`)
- File attachments (`files`)

---

## **3. Structured Content Model**

---

## **3.1 Content Definition**

```
content : Schema(T)
```

Where:

- T is a **Template**
- Schema is dynamically defined per template

---

### **Example**

```
content = {
    sample_name     : string,
    computed_files  : List<FileID>
}
```

---

### **Key Property**

⚠️ Content does NOT store file paths directly  
It stores **FileID references**

---

### **Reference Semantics**

```
content.computed_files[i]  --->  FileID
```

---

### **Resolution Chain**

```
Content → FileID → File → path → Physical Storage
```

---

### **Cardinality**

```
Content (1) ─── (N) FileID
```

---

## **4. File Model (Embedded Design)**

---

## **4.1 File Definition**

Files are **embedded inside Meta**, NOT standalone entities.

```
File {
    file_id : UUID
    path    : string
    is_image: bool
}
```

---

### **Ownership**

```
f ∈ m.files
```

---

### **Key Design Principle**

⚠️ Files are NOT top-level entities  
They exist ONLY within Meta objects

---

### **File Resolution**

#### **Step 1 — Reference**

```
FileID (in content)
```

#### **Step 2 — Resolve in Meta**

```
FileID → m.files[file_id]
```

#### **Step 3 — Physical Path**

```
File.path → physical storage
```

---

### **Example Path**

```
_fs/data/2025/04/sample_A.log
_fs/data/2025/04/result_01.png
```

---

## **5. Physical Storage Layer**

---

### **Definition**

External system storing actual files.

```
PhysicalFileStorage (external)
```

---

### **Characteristics**

- Not part of logical data model
- Accessed via `File.path`
- Could be:
  - Object storage (S3, OSS)
  - Distributed FS
  - Local FS

---

## **6. Template System**

---

## **6.1 Template Definition**

```
Template {
    template_id : TemplateID
    title       : string
    category    : CategoryID
    schema      : Schema(T)
}
```

---

### **Semantics**

- Defines structure of `content`
- Acts as **schema provider**

---

### **Binding**

```
DataRecord.key[1] → Template
```

Label:

```
schema binding
```

---

### **Cardinality**

```
Template (1) ─── (N) DataRecord
```

---

## **7. User Model**

---

### **Definition**

```
User {
    user_id  : UserID
    metadata : JSON
}
```

---

### **Relationships**

#### **Ownership**

```
DataRecord.key[0] → User
```

#### **Review**

```
Meta.reviewer → User
```

---

## **8. Project and Subject Model**

---

### **Structures**

```
Project {
    project_id : ProjectID
    name       : string
}

Subject {
    subject_id : SubjectID
    name       : string
}
```

---

### **Relationships**

```
DataRecord.key[2] → Project
DataRecord.key[3] → Subject
```

---

### **Hierarchy**

```
Project (1) ─── (N) Subject
```

Label:

```
belongs to
```

---

## **9. Category Tree**

---

### **Definition**

```
Category {
    category_id : CategoryID
    parent_id   : CategoryID?   // nullable
}
```

---

### **Structure**

- Tree / DAG hierarchy
- Used for template classification

---

### **Relationship**

```
Template.category → Category
```

Label:

```
classified as
```

---

## **10. Relationship Semantics Summary**

---

### **10.1 Containment (Solid Line)**

```
Dataset → DataRecord
DataRecord → Meta
Project → Subject
```

---

### **10.2 Attribute References (Solid Arrow)**

```
key[0] → User
key[1] → Template
key[2] → Project
key[3] → Subject
Meta.reviewer → User
Template.category → Category
```

---

### **10.3 Indirect Resolution (Dashed)**

```
content → FileID
FileID → files[file_id]
files.path → physical storage
```

---

## **11. Key Design Insights (Important for Implementation)**

---

### **11.1 Two-Level Indirection for Files**

```
content → file_id → files → path
```

✔ 优点：

- decouples schema from storage
- supports multiple representations
- allows file metadata enrichment

---

### **11.2 Template-Driven Schema**

```
content : Schema(T)
```

✔ 实现建议：

- JSON Schema / dynamic schema registry
- or relational field registry

---

### **11.3 Embedded File Model**

Files are:

- scoped within Meta
- version-aware (if Meta is versioned)
- not globally indexed by default

---

### **11.4 Composite Key Strategy**

```
key = (User, Template, Project, Subject, flags)
```

✔ 实现建议：

- 可拆为列存（推荐）
- 或保持 tuple + projection layer

---

### **11.5 Meta as Version/Variant Layer**

```
metas : List<Meta>
```

Possible meanings:

- version history
- multiple experiments
- different processing stages

---

## **12. Minimal Implementation Mapping (Optional)**

---

### **Relational Mapping Suggestion**

| **Concept** | **Table**          |
| ----------- | ------------------ |
| Dataset     | datasets           |
| DataRecord  | records            |
| Meta        | metas              |
| File        | files (FK to meta) |
| Template    | templates          |
| User        | users              |
| Project     | projects           |
| Subject     | subjects           |
| Category    | categories         |

---

## **13. Final Summary**

This model defines a **semi-structured, template-driven scientific data system** with:

- Dataset as a set of records
- Record as a tuple-indexed entity
- Meta as composite data container
- Content as schema-driven structured data
- Files as embedded attachments
- Indirect file resolution pipeline
- Strong linkage to user / project / subject / template / category

---


